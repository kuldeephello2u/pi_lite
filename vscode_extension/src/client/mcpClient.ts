import * as vscode from 'vscode';
import * as crypto from 'crypto';
import WebSocket from "ws";
import { DirectSocketClient } from './socketClient';

type MCPRequest = {
  id: number;
  method: string;
  params: any;
};

type PendingRequest = {
  method: string;
  startedAt: number;
  resolve: (res: any) => void;
};

/**
 * MCPClient: The "Synapse" connecting the IDE to the Brain.
 * Uses persistent WebSockets for low-latency perception streams.
 * WITH: Exponential backoff, rate-limit handling, and backpressure management
 */
export class MCPClient {
  private ws: WebSocket | null = null;
  private requestId = 0;
  private pending = new Map<number, PendingRequest>();
  private reconnectTimeout: NodeJS.Timeout | null = null;
  private _reconnectBackoff = 500; // [L-7] Start at 500ms backoff
  private maxRetryBackoff = 5000; // 5 seconds max
  private readonly maxPending = 128;
  private readonly maxBacklogBytes = 65536;
  private circuitOpenUntil = 0;
  private consecutiveTimeouts = 0;
  private disposed = false;
  private rateLimitRemaining = 1000; // Track rate limit tokens
  private rateLimitReset = Date.now() + 60000; // Reset every 60s
  private _streamCursor = 0; // [V2.0] Continuity Cursor
  private socketClient: DirectSocketClient | null = null;
  private currentSocketPath: string | null = null;
  private currentGenerationId: string | null = null;
  public onReconnect: () => void = () => {};
  public onNotification: (msg: any) => void = (_msg) => {};

  constructor(private url: string = vscode.workspace.getConfiguration('piLite').get<string>('mcpUrl') || "ws://localhost:9841") {
    // [V3.0] Try to discover and activate DirectSocket immediately (bypasses WebSocket)
    this.tryDiscoverDirectSocket();
    
    // WebSocket connection is optional - it's a fallback for cold-path tools
    this.connect();
  }

  private tryDiscoverDirectSocket() {
    try {
      // Try environment variable first
      const socketPath = process.env.PI_LITE_SOCKET || 
                        process.env.HOME ? `${process.env.HOME}/.pi_lite/active_rpc.sock` : null;
      
      if (socketPath) {
        console.log(`[PI_LITE] Attempting direct socket discovery at ${socketPath}...`);
        this.socketClient = new DirectSocketClient(socketPath);
        
        // Try to connect immediately
        this.socketClient.connect()
          .then(() => {
            this.currentSocketPath = socketPath;
            this.currentGenerationId = "DIRECT_DISCOVERY";
            console.log(`[PI_LITE] Direct socket activated: ${socketPath}`);
            this.onReconnect();
          })
          .catch(err => {
            console.warn(`[PI_LITE] Direct socket discovery failed: ${err}`);
            this.socketClient = null;
          });
      }
    } catch (err) {
      console.warn(`[PI_LITE] Socket discovery error: ${err}`);
    }
  }

  public reconnect() {
    if (this.disposed) {
      return;
    }
    if (this.reconnectTimeout) {
      clearTimeout(this.reconnectTimeout);
      this.reconnectTimeout = null;
    }
    if (this.ws) {
      this.ws.removeAllListeners();
      try {
        this.ws.close();
      } catch {
        // Already closed.
      }
    }
    this.url = vscode.workspace.getConfiguration('piLite').get<string>('mcpUrl') || this.url;
    this.tryDiscoverDirectSocket();
    this.connect();
  }

  private connect() {
    if (this.disposed) {
      return;
    }
    console.log(`[PI_LITE] Attempting WebSocket connection to ${this.url}...`);
    this.ws = new WebSocket(this.url);

    this.ws.on("open", () => {
      console.log("[PI_LITE] Connected to MCP Bridge (WebSocket)");
      if (this.reconnectTimeout) {
        clearTimeout(this.reconnectTimeout);
        this.reconnectTimeout = null;
      }
      this._reconnectBackoff = 500; // [L-7] Reset backoff on success
      this.onReconnect();

      // [V3.0] Request initialize to get socket_path (provides redundancy if direct socket fails)
      this.request('initialize', { 
        project_root: vscode.workspace.workspaceFolders?.[0]?.uri.fsPath || "" 
      }).catch(err => console.warn("[PI_LITE] Initialize via WebSocket failed (expected if no server): ", err));
    });

    this.ws.on("message", (data: WebSocket.RawData) => {
      try {
        const msg: any = JSON.parse(data.toString());
        
        // Handle rate-limit headers
        if (msg.headers) {
          const remaining = parseInt(msg.headers['x-ratelimit-remaining'] || '1000');
          const reset = parseInt(msg.headers['x-ratelimit-reset'] || Date.now().toString());
          this.rateLimitRemaining = remaining;
          this.rateLimitReset = reset;
          if (remaining < 10) {
            console.warn(`[PI_LITE] Rate limit warning: ${remaining} requests remaining`);
          }
        }
        
        // [V2.0] Track sequence ID for continuity
        if (msg.seq !== undefined) {
          this._streamCursor = Math.max(this._streamCursor, msg.seq);
        }
        
        if (msg.id !== undefined && this.pending.has(msg.id)) {
          const pending = this.pending.get(msg.id)!;
          this.pending.delete(msg.id);
          this.consecutiveTimeouts = 0;
          
          // Check for error responses (including 429)
          if (msg.error) {
            if (msg.error.code === 429 || msg.error.status === 'RESOURCE_EXHAUSTED') {
              console.warn(`[PI_LITE] Rate limited (429): ${msg.error.message}`);
              pending.resolve({ error: msg.error, retryable: true });
            } else {
              pending.resolve(msg.result || { error: msg.error });
            }
          } else {
            pending.resolve(msg.result);
            
            // [V3.0] Auto-Discovery: Check for direct transport handover
            if (msg.result?.status === 'initialized' && msg.result.socket_path) {
              this.setupDirectSocket(msg.result);
            }
          }
        } else {
          // Push notification (no ID)
          this.onNotification(msg);
        }
      } catch (err) {
        console.error("[PI_LITE] Invalid response:", err);
      }
    });

    this.ws.on("close", () => {
      if (this.disposed) {
        return;
      }
      // [FIX] Only log warning if we had a successful connection before
      if (this.ws && this.ws.readyState === WebSocket.OPEN) {
        console.warn("[PI_LITE] WebSocket disconnected. Relying on direct socket if available.");
      } else {
        console.debug("[PI_LITE] WebSocket never connected (expected if server unavailable)");
      }
      
      // [V1.9] Drain all pending promises to prevent memory leaks and UI hangs
      this.pending.forEach((pending) => {
        pending.resolve({ error: { message: "WebSocket disconnected, using direct socket", code: "TRANSPORT_ERROR" } });
      });
      this.pending.clear();
      
      // [FIX] Graceful reconnection with longer backoff
      if (!this.reconnectTimeout) {
        this.reconnectTimeout = setTimeout(() => {
          this.reconnectTimeout = null;
          if (!this.disposed) {
            this.connect();
          }
        }, Math.min(30000, this._reconnectBackoff)); // Cap at 30s
        this._reconnectBackoff = Math.min(30000, this._reconnectBackoff * 1.5);
      }
    });

    this.ws.on("error", (err) => {
      // [FIX] Don't spam console if WebSocket server isn't running
      console.debug("[PI_LITE] WebSocket error (expected if no server running):", (err as any).message);
      // DirectSocket will handle requests if available
    });
  }

  private async setupDirectSocket(initData: any) {
    const { socket_path, generation_id } = initData;
    if (socket_path && socket_path !== this.currentSocketPath) {
      console.log(`[PI_LITE] Direct Transport Discovered: ${socket_path}`);
      if (this.socketClient) {
        this.socketClient.close();
      }
      this.currentSocketPath = socket_path;
      this.currentGenerationId = generation_id;
      this.socketClient = new DirectSocketClient(socket_path);
      try {
        await this.socketClient.connect();
        console.log(`[PI_LITE] Direct Isolated Link established at ${generation_id}`);
      } catch (e) {
        console.error(`[PI_LITE] Direct Isolated Link failed: ${e}`);
        this.socketClient = null;
      }
    }
  }

  /**
   * [LIVE SYNAPSE] Dispatches intent to the reasoning kernel via DirectSocket or WebSocket.
   */
  async evaluate(file: string, content?: string) {
    // [FIX] Try DirectSocket first (hot path), fall back to WebSocket
    if (this.socketClient && this.socketClient.isConnected()) {
      try {
        return await this.socketClient.call('evaluate', {
          file_path: file,
          content: content || '',
          timestamp_ms: Date.now()
        });
      } catch (e) {
        console.warn(`[PI_LITE] Direct evaluation failed, falling back to bridge: ${e}`);
      }
    }

    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
      return { decision: "ALLOW", reason: "Bridge unavailable, defaulting to allow", warning: "X-ray evaluation unavailable" };
    }

    return this.request('evaluate', {
        file_path: file,
        content: content,
        timestamp_ms: Date.now(),
        developer_id: "local_dev",
        session_id: "default_session",
        predicted_latency_ms: 0,
        graph_confidence: 1.0,
        current_mode: "Hard",
        override_requested: false,
        stream_cursor: this._streamCursor
    });
  }

  async perceive(intent: string, file: string, content?: string, eventId?: number, hash?: string, cursorOffset?: number) {
    const editor = vscode.window.activeTextEditor;
    const cursor_offset = cursorOffset !== undefined ? cursorOffset : ((editor && editor.document.uri.fsPath === file) 
      ? editor.document.offsetAt(editor.selection.active)
      : undefined);

    // [V3.0] Hybrid Router: Prefer Direct Socket for Hot Path
    if (this.socketClient && this.socketClient.isConnected()) {
      try {
        const res = await this.socketClient.call('perceive', {
          intent,
          file_path: file,
          content: content || '',
          event_id: eventId,
          content_hash: hash || (content ? crypto.createHash('sha256').update(content).digest('hex') : ''),
          cursor_offset
        });

        // Xray Continuity Negotiation
        if (res.generation_id !== this.currentGenerationId) {
          console.warn(`[PI_LITE] Substrate Generation Shift: ${this.currentGenerationId} -> ${res.generation_id}`);
          this.currentGenerationId = res.generation_id;
          // Result is still valid as perceive_v2 handles auto-recreation
        }

        // Add transport indicator for epistemic honesty
        res.meta = { ...(res.meta || {}), transport_mode: 'direct_uds' };
        return res;
      } catch (e) {
        console.warn(`[PI_LITE] Direct perception failed, falling back to bridge: ${e}`);
      }
    }

    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
      return { decision: "REVIEW", reason: "Transport Disconnected" };
    }

    return this.request('perceive', {
        file_path: file,
        content: content || '',
        content_hash: hash || (content ? crypto.createHash('sha256').update(content).digest('hex') : ''),
        agent_id: "local_dev",
        event_type: intent === 'typing' ? 'typing' : 'save',
        version: eventId,
        stream_cursor: this._streamCursor,
        cursor_offset
    });
  }

  public async request(method: string, params: any, retries: number = 3, currentBackoff: number = 100): Promise<any> {
    // [FIX] WebSocket is optional - if it's not connected, return graceful error
    // The caller (perceive/evaluate/simulate) will have already tried DirectSocket
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
      console.debug(`[PI_LITE] WebSocket not available for ${method}, returning neutral response`);
      // Return neutral responses that don't block the user (Fail-Soft)
      return {
        decision: "ALLOW",
        status: "offline",
        reason: "Bridge unavailable, defaulting to allow",
        transport_mode: "offline",
        warning: "X-ray analysis unavailable",
        data: { decision: "ALLOW" }
      };
    }

    if (Date.now() < this.circuitOpenUntil) {
      return { error: { message: `Circuit open: ${method}`, code: "CIRCUIT_OPEN" } };
    }

    // [M-4] Use Node.js native send-buffer backlog (_socket.writableLength)
    const backlog = (this.ws as any)._socket?.writableLength || 0;
    if (backlog > this.maxBacklogBytes) {
      console.warn(`[PI_LITE] WebSocket buffer full (${backlog} bytes), shedding request ${method}`);
      this.openCircuit();
      throw new Error(`MCP backlog exceeded for ${method}`);
    }

    if (this.pending.size >= this.maxPending) {
      this.shedOldestPending();
    }

    const id = ++this.requestId;
    const request: MCPRequest = { id, method, params };

    return new Promise((resolve, reject) => {
      let timeout: NodeJS.Timeout;
      let completed = false;

      const cleanup = () => {
        if (!completed) {
          completed = true;
          clearTimeout(timeout);
          this.pending.delete(id);
        }
      };

      // Adaptive timeout based on backoff state
      const timeoutMs = 5000 + currentBackoff;
      
      timeout = setTimeout(() => {
        cleanup();
        
        if (retries > 0) {
          const nextBackoff = this.increaseBackoff(currentBackoff);
          console.warn(`[PI_LITE] Request timeout for ${method}, retrying with backoff ${nextBackoff}ms`);
          this.request(method, params, retries - 1, nextBackoff)
            .then(resolve)
            .catch(reject);
        } else {
          this.consecutiveTimeouts += 1;
          if (this.consecutiveTimeouts >= 3) {
            this.openCircuit();
          }
          reject(new Error(`MCP Timeout after retries: ${method}`));
        }
      }, timeoutMs);

      this.pending.set(id, {
        method,
        startedAt: Date.now(),
        resolve: (res) => {
          cleanup();

          // Check for rate-limiting or retryable errors
          if (res && res.error && res.retryable && retries > 0) {
            const nextBackoff = this.increaseBackoff(currentBackoff);
            setTimeout(() => {
              this.request(method, params, retries - 1, nextBackoff)
                .then(resolve)
                .catch(reject);
            }, nextBackoff);
          } else {
            resolve(res);
          }
        },
      });

      try {
        this.ws!.send(JSON.stringify(request));
      } catch (err) {
        cleanup();
        reject(new Error(`Failed to send request: ${err}`));
      }
    });
  }

  private increaseBackoff(current: number): number {
    return Math.min(this.maxRetryBackoff, current * 1.5);
  }

  private sleep(ms: number): Promise<void> {
    return new Promise(resolve => setTimeout(resolve, ms));
  }

  private shedOldestPending() {
    const oldest = [...this.pending.entries()].sort((a, b) => a[1].startedAt - b[1].startedAt)[0];
    if (!oldest) {
      return;
    }
    const [id, pending] = oldest;
    this.pending.delete(id);
    console.warn(`[PI_LITE] Dropping oldest pending request (${pending.method}) under backlog pressure`);
    pending.resolve({ error: { message: "Client backlog exceeded", code: "CLIENT_BACKPRESSURE" } });
  }

  private openCircuit() {
    this.circuitOpenUntil = Date.now() + 2000;
    console.warn("[PI_LITE] MCP Circuit Open. Draining pending requests...");
    this.pending.forEach((p) => {
      p.resolve({ error: { message: "Circuit open", code: "CIRCUIT_OPEN" } });
    });
    this.pending.clear();
  }

  public dispose() {
    this.disposed = true;
    if (this.reconnectTimeout) {
      clearTimeout(this.reconnectTimeout);
      this.reconnectTimeout = null;
    }
    this.pending.forEach((pending) => {
      pending.resolve({ error: { message: "Client disposed", code: "CLIENT_DISPOSED" } });
    });
    this.pending.clear();
    if (this.ws) {
      this.ws.removeAllListeners();
      try {
        this.ws.close();
      } catch {
        // Already closed.
      }
      this.ws = null;
    }
    if (this.socketClient) {
      this.socketClient.close();
      this.socketClient = null;
    }
  }

  async getDecisionHistory(): Promise<any[]> {
    return [];
  }

  async simulate(file: string, content: string) {
    // [FIX] Try DirectSocket first (hot path), fall back to WebSocket
    if (this.socketClient && this.socketClient.isConnected()) {
      try {
        return await this.socketClient.call('simulate', {
          file_path: file,
          content: content,
          timestamp_ms: Date.now()
        });
      } catch (e) {
        console.warn(`[PI_LITE] Direct simulation failed, falling back to bridge: ${e}`);
      }
    }

    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
      return { decision: "ALLOW", reason: "Bridge unavailable, defaulting to allow", warning: "X-ray simulation unavailable" };
    }

    return this.request('simulate', {
      file_path: file,
      content,
      timestamp_ms: Date.now()
    });
  }

  async simulateAction(action: any) { 
    // [V3.0] Map simulateAction to standard simulation pipeline
    if (this.socketClient && this.socketClient.isConnected()) {
        try {
            return await this.socketClient.call('simulate', { 
                action, 
                timestamp_ms: Date.now() 
            });
        } catch (e) {
            console.warn(`[PI_LITE] Direct simulateAction failed: ${e}`);
        }
    }
    
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
        return { decision: "ALLOW", reason: "Simulation offline (fail-soft)" };
    }

    return this.request('simulate', { action, timestamp_ms: Date.now() }); 
  }
  
  async setBranch(branchName: string) {
    if (this.socketClient && this.socketClient.isConnected()) {
      try {
        return await this.socketClient.call('set_branch', { branch: branchName });
      } catch (e) {
        console.warn(`[PI_LITE] Direct branch set failed, falling back to bridge: ${e}`);
      }
    }

    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
      console.debug("[PI_LITE] WebSocket unavailable for set_branch, skipping");
      return { status: "offline", message: "Bridge unavailable" };
    }

    return this.request('set_branch', { branch: branchName });
  }

  async simulateRefactor(_proposal: any) {
    return { success: true, regressions: [] };
  }

  async shutdownServer(reason: string = "ide_deactivate") {
    if (this.disposed || !this.ws || this.ws.readyState !== WebSocket.OPEN) {
      return;
    }
    try {
      await this.request('shutdown', { reason }, 0);
    } catch (err) {
      console.warn(`[PI_LITE] Shutdown request failed: ${err}`);
    }
  }
}

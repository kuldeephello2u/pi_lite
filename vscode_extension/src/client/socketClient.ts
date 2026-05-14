import * as net from 'net';
import { RPCRequest, RPCResponse } from './protocol';

/**
 * [V3.0] Direct Socket Transport: Bypasses the Python bridge for hot-path perception.
 * Speak natively to the Rust core via Unix Domain Sockets (UDS).
 */
export class DirectSocketClient {
    private socket: net.Socket | null = null;
    private idCounter = 0;
    private pendingRequests = new Map<number, (res: any) => void>();
    private buffer = Buffer.alloc(0);
    private currentGenerationId: string | null = null;

    constructor(private socketPath: string) {}

    public isConnected(): boolean {
        return this.socket !== null && !this.socket.destroyed;
    }

    public async connect(): Promise<void> {
        if (this.isConnected()) return;

        return new Promise((resolve, reject) => {
            console.log(`[SocketClient] Connecting to ${this.socketPath}...`);
            this.socket = net.createConnection(this.socketPath, () => {
                console.log(`[SocketClient] Connected to ${this.socketPath}`);
                resolve();
            });

            this.socket.on('data', (data) => {
                this.buffer = Buffer.concat([this.buffer, data]);
                this.processBuffer();
            });

            this.socket.on('error', (err) => {
                console.error(`[SocketClient] Transport Error: ${err.message}`);
                this.cleanup();
                reject(err);
            });

            this.socket.on('close', () => {
                console.log('[SocketClient] Connection closed by substrate');
                this.cleanup();
            });
            
            // Timeout after 2 seconds
            setTimeout(() => {
                if (!this.isConnected()) {
                    this.cleanup();
                    reject(new Error('Connection timeout'));
                }
            }, 2000);
        });
    }

    private cleanup() {
        this.socket = null;
        const err = new Error('Substrate connection closed unexpectedly');
        for (const [id, callback] of this.pendingRequests) {
            callback({
                id,
                status: 'error',
                error: { message: err.message, code: 'TRANSPORT_CLOSED' }
            });
        }
        this.pendingRequests.clear();
        this.buffer = Buffer.alloc(0);
    }

    private processBuffer() {
        while (this.buffer.length >= 4) {
            const length = this.buffer.readUInt32BE(0);
            if (this.buffer.length >= 4 + length) {
                const message = this.buffer.subarray(4, 4 + length).toString('utf8');
                this.buffer = this.buffer.subarray(4 + length);
                try {
                    const response = JSON.parse(message);
                    const callback = this.pendingRequests.get(response.id);
                    if (callback) {
                        this.pendingRequests.delete(response.id);
                        callback(response);
                    }
                } catch (e) {
                    console.error(`[SocketClient] Protocol Corruption: Failed to parse JSON: ${e}`);
                }
            } else {
                break; // Wait for more data
            }
        }
    }

    /**
     * Executes a high-performance RPC call directly on the substrate.
     */
    public async call(method: string, params: any): Promise<any> {
        if (!this.isConnected()) {
            await this.connect();
        }

        const id = ++this.idCounter;
        const request: RPCRequest = { id, method, params };
        const payload = Buffer.from(JSON.stringify(request), 'utf8');
        const header = Buffer.alloc(4);
        header.writeUInt32BE(payload.length, 0);

        return new Promise((resolve, reject) => {
            const timeout = setTimeout(() => {
                this.pendingRequests.delete(id);
                reject(new Error(`RPC Timeout: ${method}`));
            }, 5000);

            this.pendingRequests.set(id, (res) => {
                clearTimeout(timeout);
                if (res.status === 'error') {
                    reject(new Error(res.error?.message || 'Unknown substrate error'));
                } else {
                    resolve(res.result);
                }
            });

            if (this.socket) {
                this.socket.write(Buffer.concat([header, payload]));
            } else {
                reject(new Error('Socket disconnected during write'));
            }
        });
    }

    public close() {
        if (this.socket) {
            this.socket.destroy();
            this.cleanup();
        }
    }
}

import * as net from 'net';
import { RPCRequest } from './protocol';

/**
 * DirectSocketClient speaks to the Rust substrate over a length-prefixed Unix socket.
 * It is a transport optimization only; callers receive the RPC result payload, not
 * the transport envelope.
 */
export class DirectSocketClient {
    private socket: net.Socket | null = null;
    private idCounter = 0;
    private pendingRequests = new Map<number, (res: any) => void>();
    private buffer = Buffer.alloc(0);
    private connectTimeout: NodeJS.Timeout | null = null;

    constructor(private socketPath: string) {}

    public isConnected(): boolean {
        return this.socket !== null && !this.socket.destroyed;
    }

    public async connect(): Promise<void> {
        if (this.isConnected()) return;

        return new Promise((resolve, reject) => {
            if (this.connectTimeout) {
                clearTimeout(this.connectTimeout);
            }
            this.connectTimeout = setTimeout(() => {
                this.connectTimeout = null;
                if (!this.isConnected()) {
                    this.cleanup();
                    reject(new Error('Connection timeout'));
                }
            }, 2000);

            this.socket = net.createConnection(this.socketPath, () => {
                if (this.connectTimeout) {
                    clearTimeout(this.connectTimeout);
                    this.connectTimeout = null;
                }
                resolve();
            });

            this.socket.on('data', (data) => {
                this.buffer = Buffer.concat([this.buffer, data]);
                this.processBuffer();
            });

            this.socket.on('error', (err) => {
                this.cleanup();
                reject(err);
            });

            this.socket.on('close', () => {
                this.cleanup();
            });
        });
    }

    private cleanup() {
        if (this.connectTimeout) {
            clearTimeout(this.connectTimeout);
            this.connectTimeout = null;
        }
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
                    // Protocol corruption is intentionally surfaced to callers via timeout/transport errors.
                }
            } else {
                break;
            }
        }
    }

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
                    resolve(res.result ?? res);
                }
            });

            if (this.socket) {
                this.socket.write(Buffer.concat([header, payload]));
            } else {
                this.pendingRequests.delete(id);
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

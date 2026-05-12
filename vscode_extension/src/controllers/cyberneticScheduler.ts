export enum Priority {
  IMMEDIATE = 0,
  SAVE = 1,
  TYPING = 2
}

export interface PIEvent {
  id: number;
  file: string;
  priority: Priority;
  timestamp: number;
  payload: any;
  callback: () => Promise<any>;
}

export class TokenBucket {
  capacity: number;
  tokens: number;
  refillRate: number; // tokens/sec
  lastRefill: number;

  constructor(capacity: number, refillRate: number) {
    this.capacity = capacity;
    this.tokens = capacity;
    this.refillRate = refillRate;
    this.lastRefill = Date.now();
  }

  refill() {
    const now = Date.now();
    const delta = (now - this.lastRefill) / 1000;
    this.tokens = Math.min(this.capacity, this.tokens + delta * this.refillRate);
    this.lastRefill = now;
  }

  tryConsume(): boolean {
    this.refill();
    if (this.tokens >= 1) {
      this.tokens -= 1;
      return true;
    }
    return false;
  }
}

export class PIDController {
  kp: number;
  ki: number;
  kd: number;
  integral = 0;
  prevError = 0;

  constructor(kp: number, ki: number, kd: number) {
    this.kp = kp;
    this.ki = ki;
    this.kd = kd;
  }

  update(target: number, current: number): number {
    const error = target - current;
    this.integral += error;
    const derivative = error - this.prevError;
    this.prevError = error;
    return this.kp * error + this.ki * this.integral + this.kd * derivative;
  }
}

export class CyberneticScheduler {
  private queues: Map<Priority, PIEvent[]> = new Map();
  private buckets: Map<Priority, TokenBucket> = new Map();
  private pid = new PIDController(0.1, 0.01, 0.05);
  private targetLatency = 100; // ms
  private globalId = 0;

  constructor() {
    [Priority.IMMEDIATE, Priority.SAVE, Priority.TYPING].forEach(p => {
      this.queues.set(p, []);
    });

    this.buckets.set(Priority.IMMEDIATE, new TokenBucket(Infinity, Infinity));
    this.buckets.set(Priority.SAVE, new TokenBucket(20, 20));
    this.buckets.set(Priority.TYPING, new TokenBucket(5, 5));
  }

  enqueue(file: string | PIEvent, priority?: Priority, payload?: any, callback?: () => Promise<any>) {
    let event: PIEvent;
    
    if (typeof file === 'string') {
      event = {
        id: this.globalId++,
        file,
        priority: priority!,
        timestamp: Date.now(),
        payload,
        callback: callback!
      };
    } else {
      event = file;
    }

    const queue = this.queues.get(event.priority)!;
    const idx = queue.findIndex(e => e.file === event.file);
    if (idx !== -1) {
      queue[idx] = event;
    } else {
      queue.push(event);
    }
  }

  dequeue(): PIEvent | null {
    // IMMEDIATE bypass
    const immediate = this.queues.get(Priority.IMMEDIATE)!;
    if (immediate.length) return immediate.shift()!;

    for (const p of [Priority.SAVE, Priority.TYPING]) {
      const bucket = this.buckets.get(p)!;
      const queue = this.queues.get(p)!;

      if (queue.length && bucket.tryConsume()) {
        return queue.shift()!;
      }
    }

    return null;
  }

  adjust(observedLatencyMs: number) {
    const correction = this.pid.update(this.targetLatency, observedLatencyMs);
    const typingBucket = this.buckets.get(Priority.TYPING)!;
    
    // Self-tuning: adjust refill rate but keep within bounds [0.5, 50]
    typingBucket.refillRate = Math.min(50, Math.max(0.5, typingBucket.refillRate + correction));
    
    if (correction !== 0) {
        console.log(`[Cybernetic] PID Adjustment: correction=${correction.toFixed(2)}, new typingRate=${typingBucket.refillRate.toFixed(2)}`);
    }
  }

  getStatus() {
    return {
      queues: Array.from(this.queues.entries()).map(([p, q]) => ({ priority: p, depth: q.length })),
      rates: Array.from(this.buckets.entries()).map(([p, b]) => ({ priority: p, rate: b.refillRate }))
    };
  }
}

export class PIExecutor {
  private isRunning = false;
  private errorBackoff = 100; // ms
  private maxErrorBackoff = 5000;

  constructor(private scheduler: CyberneticScheduler) {}

  async start() {
    if (this.isRunning) return;
    this.isRunning = true;

    while (this.isRunning) {
      const event = this.scheduler.dequeue();

      if (!event) {
        await new Promise(resolve => setTimeout(resolve, 10));
        continue;
      }

      const start = Date.now();
      try {
        await event.callback();
        const latency = Date.now() - start;
        this.scheduler.adjust(latency);
        // Reset backoff on success
        this.errorBackoff = 100;
      } catch (e: any) {
        const latency = Date.now() - start;
        console.error(`[Executor] Event ${event.id} failed (${latency}ms):`, e);
        
        // Check if error is retryable (not rate-limit or server errors)
        const isRetryable = e.message && !e.message.includes('Transport Offline');
        
        if (isRetryable && this.errorBackoff < this.maxErrorBackoff) {
          // Back off and re-enqueue the event for retry
          this.errorBackoff = Math.min(this.maxErrorBackoff, this.errorBackoff * 1.5);
          console.warn(`[Executor] Backing off ${this.errorBackoff.toFixed(0)}ms before retry...`);
          
          await new Promise(resolve => setTimeout(resolve, this.errorBackoff));
          // Re-enqueue the event
          this.scheduler.enqueue(event);
        } else if (!isRetryable) {
          console.error(`[Executor] Non-retryable error, dropping event ${event.id}`);
        }
        
        this.scheduler.adjust(latency + this.errorBackoff);
      }
    }
  }

  stop() {
    this.isRunning = false;
  }
}

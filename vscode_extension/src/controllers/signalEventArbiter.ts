import { SignalEventScheduler, Priority, SignalEvent, SignalEventExecutor } from './signalEventScheduler';

/**
 * SignalEventArbiter: V35 Signal Regulation.
 * Regulates the flow of IDE events into the PI Engine using 
 * Priority Scheduling, Token Bucket backpressure, and signal coalescing.
 */
export { Priority as EventPriority };
export interface XraySignalEvent extends SignalEvent {}

export class SignalEventArbiter {
    private scheduler: SignalEventScheduler;
    private executor: SignalEventExecutor;

    constructor() {
        this.scheduler = new SignalEventScheduler();
        this.executor = new SignalEventExecutor(this.scheduler);
        this.executor.start().catch(e => console.error('[Arbiter] Executor crashed:', e));
    }

    /**
     * Enqueue a new signal event.
     * Handles deduplication and priority-based scheduling.
     */
    public enqueue(event: XraySignalEvent) {
        this.scheduler.enqueue(
            event.file || 'unknown',
            event.priority as unknown as Priority,
            event.payload,
            event.callback
        );
    }

    public getStatus() {
        return this.scheduler.getStatus();
    }

    public dispose() {
        this.executor.stop();
    }
}

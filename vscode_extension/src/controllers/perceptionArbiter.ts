import { CyberneticScheduler, Priority, PIEvent, PIExecutor } from './cyberneticScheduler';

/**
 * PerceptionArbiter: V35 Cybernetic Upgrade.
 * Regulates the flow of IDE events into the PI Engine using 
 * Priority Scheduling, Token Bucket backpressure, and PID self-tuning.
 */
export { Priority as EventPriority };
export interface PerceptionEvent extends PIEvent {}

export class PerceptionArbiter {
    private scheduler: CyberneticScheduler;
    private executor: PIExecutor;

    constructor() {
        this.scheduler = new CyberneticScheduler();
        this.executor = new PIExecutor(this.scheduler);
        this.executor.start().catch(e => console.error('[Arbiter] Executor crashed:', e));
    }

    /**
     * Enqueue a new perception event.
     * Handles deduplication and priority-based scheduling.
     */
    public enqueue(event: PerceptionEvent) {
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

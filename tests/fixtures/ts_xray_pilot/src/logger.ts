/** Logger interface for dependency injection. */
export interface ILogger {
  log(message: string): void;
}

/** Concrete console logger. */
export class ConsoleLogger implements ILogger {
  log(message: string): void {
    console.log(`[LOG] ${message}`);
  }
}


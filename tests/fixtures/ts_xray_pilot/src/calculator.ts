import { ILogger } from "./logger";

/** Core computation target — primary analysis subject for H4 pilot. */
export class Calculator {
  private logger: ILogger;

  constructor(logger: ILogger) {
    this.logger = logger;
  }

  /** Add two numbers and log the result. */
  add(a: number, b: number): number {
    const result = a + b;
    this.logger.log(`add(${a}, ${b}) = ${result}`);
    return result;
  }

  /** Multiply two numbers. */
  multiply(a: number, b: number): number {
    this.logger.log(`multiply(${a}, ${b})`);
    return a * b;
  }
}


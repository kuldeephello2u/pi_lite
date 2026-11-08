/**
 * Dynamic dispatcher using 'any' type cast; candidate only.
 */
export class DynamicDispatcher {
  public invokeDynamic(target: any, methodName: string, ...args: any[]): any {
    // Untyped dynamic dispatch
    return target[methodName](...args);
  }
}


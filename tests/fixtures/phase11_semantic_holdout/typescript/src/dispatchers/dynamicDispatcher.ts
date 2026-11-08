export class DynamicDispatcher {
  public invokeDynamic(target: any, methodName: string, ...args: any[]): any {
    return target[methodName](...args);
  }
}


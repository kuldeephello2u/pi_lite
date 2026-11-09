export class DynamicReflectionDispatcher {
  public invokeDynamic(target: any, methodName: string, eventName: string, payload: any): any {
    // Dynamic bracket reflection candidate
    return target[methodName](eventName, payload);
  }
}


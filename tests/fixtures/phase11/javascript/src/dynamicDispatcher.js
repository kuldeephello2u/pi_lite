/**
 * Dynamic dispatcher using bracket syntax reflection. Heuristic candidate only.
 */
export class DynamicDispatcher {
  invokeDynamic(target, methodName, ...args) {
    if (typeof target[methodName] === "function") {
      return target[methodName](...args);
    }
    throw new TypeError(`Method ${methodName} is not a function`);
  }
}


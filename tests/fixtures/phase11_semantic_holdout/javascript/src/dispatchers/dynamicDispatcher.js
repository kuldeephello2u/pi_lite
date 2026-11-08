/**
 * Reflection dispatcher using dynamic bracket syntax with runtime variable.
 * Heuristic candidate only.
 */
export class DynamicDispatcher {
  reflectDispatch(target, methodName, ...args) {
    if (typeof target[methodName] === "function") {
      return target[methodName](...args);
    }
    throw new TypeError(`Method ${methodName} is not a function on target`);
  }
}

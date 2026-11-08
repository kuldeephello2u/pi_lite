/**
 * Heuristic candidate: Dynamic reflection call via bracket access target[methodName](...args).
 */
export function dynamicReflect(target, methodName, ...args) {
  return target[methodName](...args);
}


/// Dynamic dispatcher using Dart dynamic type; candidate only.
class DynamicDispatcher {
  dynamic invokeDynamic(dynamic target, String methodName, dynamic arg) {
    // Untyped dynamic invocation
    if (methodName == 'processOrder') {
      return target.processOrder(arg);
    }
    return null;
  }
}


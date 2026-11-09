class DynamicPaymentRouter {
  dynamic invokeDynamic(dynamic target, String method, dynamic arg) {
    if (method == 'executeTransaction') {
      return target.executeTransaction(arg, 0.0);
    }
    return null;
  }
}


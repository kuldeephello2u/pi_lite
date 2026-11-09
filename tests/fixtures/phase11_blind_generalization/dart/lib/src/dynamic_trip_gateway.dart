class DynamicTripGateway {
  dynamic invokeDynamic(dynamic target, String method, dynamic args) {
    if (method == 'dispatchDriver') {
      return target.dispatchDriver(args, '');
    }
    return null;
  }
}


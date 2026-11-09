import 'extensions.dart';
import 'mixins.dart';

class ServiceCaller {
  String executeUnambiguousExtension(double amount) {
    return amount.formatCurrency();
  }

  String executeExplicitDisambiguatedExtension(String input) {
    return StringSanitizerA(input).sanitize();
  }

  String executeClassPrecedence(OverridingWorker worker) {
    return worker.getOperationStatus();
  }

  String executeMixinPrecedence(MixinPrecedenceWorker worker) {
    return worker.getOperationStatus();
  }
}


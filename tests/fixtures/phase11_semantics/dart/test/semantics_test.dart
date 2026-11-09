import '../lib/semantics.dart';

void main() {
  final caller = ServiceCaller();
  final result = caller.executeUnambiguousExtension(19.99);
  if (result.isEmpty) {
    throw StateError('Empty result');
  }

  final disambiguated = caller.executeExplicitDisambiguatedExtension('  Hello  ');
  if (disambiguated != 'Hello') {
    throw StateError('Disambiguation failed');
  }

  final overriding = OverridingWorker();
  if (caller.executeClassPrecedence(overriding) != 'OVERRIDDEN_WORKER_STATUS') {
    throw StateError('Class precedence failed');
  }

  final mixinPrecedence = MixinPrecedenceWorker();
  if (caller.executeMixinPrecedence(mixinPrecedence) != 'TELEMETRY_STATUS') {
    throw StateError('Mixin precedence failed');
  }
}


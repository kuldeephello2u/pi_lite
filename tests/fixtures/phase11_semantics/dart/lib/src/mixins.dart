mixin AuditLogMixin {
  String getOperationStatus() => 'AUDIT_LOG_STATUS';
}

mixin TelemetryMixin {
  String getOperationStatus() => 'TELEMETRY_STATUS';
}

class BaseWorker {
  String getOperationStatus() => 'BASE_WORKER_STATUS';
}

/// Class method overrides both mixin and superclass
class OverridingWorker extends BaseWorker with AuditLogMixin, TelemetryMixin {
  @override
  String getOperationStatus() => 'OVERRIDDEN_WORKER_STATUS';
}

/// Last mixin (TelemetryMixin) overrides earlier mixin (AuditLogMixin) and BaseWorker
class MixinPrecedenceWorker extends BaseWorker with AuditLogMixin, TelemetryMixin {}


import 'ride_contract.dart';
import 'audit_mixin.dart';

class RideDispatchService with RideAuditMixin implements IRideReceiver {
  final String region;

  RideDispatchService({this.region = 'US_WEST'});

  @override
  bool dispatchDriver(String tripId, String riderId) {
    recordAudit(tripId);
    return true;
  }
}


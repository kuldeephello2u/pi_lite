import 'ride_contract.dart';

class FleetAllocator {
  final IRideReceiver receiver;

  FleetAllocator(this.receiver);

  bool allocateTrip(String tripId, String riderId) {
    return receiver.dispatchDriver(tripId, riderId);
  }
}


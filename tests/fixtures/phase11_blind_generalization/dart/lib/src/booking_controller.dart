import 'ride_dispatch_service.dart';

class BookingController {
  final RideDispatchService dispatchService;

  BookingController(this.dispatchService);

  bool createBooking(String tripId, String riderId) {
    return dispatchService.dispatchDriver(tripId, riderId);
  }
}


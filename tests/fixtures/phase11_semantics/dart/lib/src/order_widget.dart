import 'service_target.dart';

abstract class Widget {
  const Widget();
}

class Text extends Widget {
  final String text;
  const Text(this.text);
}

class BuildContext {}

class ElevatedButton extends Widget {
  final void Function() onPressed;
  final Widget child;
  const ElevatedButton({required this.onPressed, required this.child});
}

class OrderWidget {
  final TargetOrderService service;
  OrderWidget(this.service);

  Widget build(BuildContext context) {
    return ElevatedButton(
      onPressed: () {
        service.executeOrder('ORD-123');
      },
      child: const Text('Execute'),
    );
  }
}

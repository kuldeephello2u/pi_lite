/// Single unambiguous extension on double
extension CurrencyFormatter on double {
  String formatCurrency() => '\$$this';
}

/// Ambiguous extensions in scope on String
extension StringSanitizerA on String {
  String sanitize() => trim();
}

extension StringSanitizerB on String {
  String sanitize() => toLowerCase();
}


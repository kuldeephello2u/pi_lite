// Incompatible signature: parameter types and return type conflict with ITelemetryEmitter
export class IncompatibleSignatureEmitter {
  public emitEvent(eventName: number, payload: boolean): boolean {
    return eventName > 0 && payload;
  }
}


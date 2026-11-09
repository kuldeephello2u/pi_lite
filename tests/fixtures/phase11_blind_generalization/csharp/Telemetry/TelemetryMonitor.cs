namespace Aerospace.Telemetry;

/// <summary>
/// Negative control in unrelated namespace Aerospace.Telemetry.
/// </summary>
public class TelemetryMonitor
{
    public string StreamId { get; }

    public TelemetryMonitor(string streamId = "telemetry_downlink")
    {
        StreamId = streamId;
    }

    /// <summary>
    /// Negative control: identical method name PlotCourse in unrelated namespace.
    /// </summary>
    public bool PlotCourse(string telemetryBatchId)
    {
        return !string.IsNullOrEmpty(telemetryBatchId);
    }
}

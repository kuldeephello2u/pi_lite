namespace Healthcare.Audit;

/// <summary>
/// Negative control in unrelated namespace Healthcare.Audit.
/// </summary>
public class AuditMonitor
{
    public string Channel { get; }

    public AuditMonitor(string channel = "healthcare_audit")
    {
        Channel = channel;
    }

    /// <summary>
    /// Negative control: identical method name ProcessInvoice in unrelated namespace.
    /// </summary>
    public bool ProcessInvoice(string auditLogId)
    {
        return !string.IsNullOrEmpty(auditLogId);
    }
}

namespace Phase11.Audit;

/// <summary>
/// Negative Control: AuditLogger defines ProcessOrder in unrelated namespace Phase11.Audit.
/// </summary>
public class AuditLogger
{
    public string Channel { get; }

    public AuditLogger(string channel = "cs_audit")
    {
        Channel = channel;
    }

    /// <summary>
    /// Negative control: identical method name ProcessOrder but in unrelated namespace.
    /// </summary>
    public bool ProcessOrder(string auditLogId)
    {
        return !string.IsNullOrEmpty(auditLogId);
    }
}


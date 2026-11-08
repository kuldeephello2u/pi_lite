<?php

declare(strict_types=1);

namespace App\Logging;

/**
 * Negative Control: AuditLogger defines processOrder in unrelated namespace App\Logging.
 */
class AuditLogger
{
    private string $channel;

    public function __construct(string $channel = 'php_audit')
    {
        $this->channel = $channel;
    }

    /**
     * Negative control: identical method name processOrder but in unrelated namespace.
     */
    public function processOrder(string $auditEntryId): bool
    {
        return !empty($auditEntryId);
    }
}


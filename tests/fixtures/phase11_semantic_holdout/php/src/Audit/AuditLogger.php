<?php

declare(strict_types=1);

namespace App\Audit;

/**
 * Negative Control 1: AuditLogger defines dispatchAlert in unrelated namespace App\Audit.
 */
class AuditLogger
{
    public function dispatchAlert(string $auditMessage): bool
    {
        return !empty($auditMessage);
    }
}


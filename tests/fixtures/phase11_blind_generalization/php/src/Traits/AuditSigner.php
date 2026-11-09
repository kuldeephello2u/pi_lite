<?php
declare(strict_types=1);

namespace App\Traits;

trait AuditSigner
{
    public function signAudit(string $docId, string $actor): string
    {
        return sprintf("AUDIT:%s:%s", $docId, $actor);
    }
}


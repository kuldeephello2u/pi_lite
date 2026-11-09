<?php
declare(strict_types=1);

namespace App\Documents;

use App\Contracts\DocumentSignerInterface;
use App\Traits\AuditSigner;
use App\Traits\TimestampSigner;

class DocumentWorkflowService implements DocumentSignerInterface
{
    use AuditSigner, TimestampSigner;

    public function __construct(
        private string $vaultPath = "/var/docs",
        private bool $enableAudit = true
    ) {}

    public function publishDocument(string $docId, string $status): bool
    {
        if ($this->enableAudit) {
            $this->signAudit($docId, "SYSTEM");
            $this->signTimestamp($docId, time());
        }
        return true;
    }
}


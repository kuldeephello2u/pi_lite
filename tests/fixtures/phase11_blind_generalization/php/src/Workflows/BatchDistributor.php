<?php
declare(strict_types=1);

namespace App\Workflows;

use App\Contracts\DocumentSignerInterface;

class BatchDistributor
{
    public function __construct(
        private DocumentSignerInterface $signer
    ) {}

    public function distributeBatch(string $batchId): bool
    {
        return $this->signer->publishDocument($batchId, "queued");
    }
}


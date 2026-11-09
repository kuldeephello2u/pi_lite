<?php
declare(strict_types=1);

namespace App\Contracts;

interface DocumentSignerInterface
{
    /**
     * Publishes and cryptographically signs a document in the workflow pipeline.
     */
    public function publishDocument(string $docId, string $status): bool;
}


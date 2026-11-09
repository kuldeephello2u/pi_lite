<?php
declare(strict_types=1);

namespace App\Workflows;

use App\Documents\DocumentWorkflowService;

class ContractManager
{
    public function __construct(
        private DocumentWorkflowService $workflowService
    ) {}

    public function processContract(string $contractId): bool
    {
        return $this->workflowService->publishDocument($contractId, "approved");
    }
}


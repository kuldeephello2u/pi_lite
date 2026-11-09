<?php
declare(strict_types=1);

namespace App\Facades;

use App\Documents\DocumentWorkflowService;

class DocumentFacade
{
    public function getDocumentWorkflowService(): DocumentWorkflowService
    {
        return new DocumentWorkflowService();
    }
}


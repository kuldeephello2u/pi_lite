<?php
declare(strict_types=1);

namespace Tests;

use App\Documents\DocumentWorkflowService;

class DocumentWorkflowTest
{
    /**
     * @test
     */
    public function testPublishDocumentSuccess(): void
    {
        $service = new DocumentWorkflowService("/tmp/docs", true);
        $result = $service->publishDocument("DOC-TEST-100", "approved");
        assert($result === true);
    }
}


<?php
declare(strict_types=1);

namespace App\Dispatch;

class DynamicPluginDispatcher
{
    public function invokeDynamic(object $target, string $method, array $params): mixed
    {
        return call_user_func_array([$target, $method], $params);
    }
}


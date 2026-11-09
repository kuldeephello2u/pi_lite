<?php

declare(strict_types=1);

namespace App\Dispatch;

class DynamicAlertRouter
{
    /**
     * Dynamic invocation candidate via call_user_func_array.
     */
    public function routeDynamic(object $target, string $methodName, array $payload = [])
    {
        if (method_exists($target, $methodName)) {
            return call_user_func_array([$target, $methodName], $payload);
        }
        throw new \BadMethodCallException("Method {$methodName} does not exist");
    }
}


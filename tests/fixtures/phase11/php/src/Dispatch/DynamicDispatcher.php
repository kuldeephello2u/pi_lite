<?php

declare(strict_types=1);

namespace App\Dispatch;

class DynamicDispatcher
{
    /**
     * Dynamic invocation via call_user_func_array; candidate only.
     */
    public function invokeDynamic(object $target, string $methodName, array $args = [])
    {
        if (method_exists($target, $methodName)) {
            return call_user_func_array([$target, $methodName], $args);
        }
        throw new \BadMethodCallException("Method {$methodName} does not exist");
    }
}


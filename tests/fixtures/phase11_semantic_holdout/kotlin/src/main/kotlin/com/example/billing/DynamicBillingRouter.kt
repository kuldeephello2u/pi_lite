package com.example.billing

import kotlin.reflect.full.functions

class DynamicBillingRouter {
    /**
     * Untyped reflection invocation candidate.
     */
    fun routeDynamic(target: Any, action: String, vararg args: Any?): Any? {
        val fn = target::class.functions.find { it.name == action }
        return fn?.call(target, *args)
    }
}


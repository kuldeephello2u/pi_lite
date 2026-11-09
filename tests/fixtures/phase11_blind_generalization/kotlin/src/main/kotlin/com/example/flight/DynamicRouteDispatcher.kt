package com.example.flight

import kotlin.reflect.full.functions

class DynamicRouteDispatcher {
    /**
     * Dynamic reflection candidate.
     */
    fun routeDynamic(target: Any, action: String, vararg args: Any?): Any? {
        val fn = target::class.functions.find { it.name == action }
        return fn?.call(target, *args)
    }
}


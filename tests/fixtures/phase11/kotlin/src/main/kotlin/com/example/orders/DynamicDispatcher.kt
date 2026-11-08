package com.example.orders

import kotlin.reflect.full.functions

class DynamicDispatcher {
    /**
     * Reflection call via kotlin-reflect functions; candidate only.
     */
    fun invokeDynamic(target: Any, methodName: String, vararg args: Any?): Any? {
        val fn = target::class.functions.find { it.name == methodName }
        return fn?.call(target, *args)
    }
}


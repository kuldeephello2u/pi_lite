package com.example.orders;

import java.lang.reflect.Method;

public class DynamicDispatcher {
    /**
     * Dynamic invocation via reflection Method.invoke; candidate only.
     */
    public Object invokeDynamic(Object target, String methodName, Object... args) throws Exception {
        Class<?>[] paramTypes = new Class<?>[args.length];
        for (int i = 0; i < args.length; i++) {
            paramTypes[i] = args[i].getClass();
        }
        Method method = target.getClass().getMethod(methodName, paramTypes);
        return method.invoke(target, args);
    }
}


package com.example.payments;

import java.lang.reflect.Method;

public class ReflectionDispatcher {
    public Object dispatchDynamic(Object target, String methodName, Object[] args) throws Exception {
        Method method = target.getClass().getMethod(methodName, String.class, double.class);
        return method.invoke(target, args);
    }
}

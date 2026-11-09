package com.hospital.ehr;

import java.lang.reflect.Method;

public class DynamicReflectionGateway {
    public Object dispatchDynamic(Object target, String methodName, Object[] args) throws Exception {
        Method method = target.getClass().getMethod(methodName, String.class, int.class);
        return method.invoke(target, args);
    }
}


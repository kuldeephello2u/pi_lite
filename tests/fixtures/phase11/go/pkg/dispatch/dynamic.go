package dispatch

import (
	"errors"
	"reflect"
)

// DynamicDispatcher performs runtime reflection calls. Must be isolated as heuristic candidate.
type DynamicDispatcher struct{}

// InvokeDynamic calls a method by name using reflection.
func (d *DynamicDispatcher) InvokeDynamic(target interface{}, methodName string, args ...interface{}) ([]reflect.Value, error) {
	val := reflect.ValueOf(target)
	method := val.MethodByName(methodName)
	if !method.IsValid() {
		return nil, errors.New("method not found")
	}
	in := make([]reflect.Value, len(args))
	for i, arg := range args {
		in[i] = reflect.ValueOf(arg)
	}
	return method.Call(in), nil
}


#pragma once

#include <string>

namespace app {

class OrderService {
public:
    explicit OrderService(std::string serviceName = "cpp_primary_service");

    /**
     * Target method for C++ semantic dependency analysis.
     */
    std::string processOrder(const std::string& orderId);

    const std::string& getServiceName() const;

private:
    std::string serviceName_;
};

} // namespace app


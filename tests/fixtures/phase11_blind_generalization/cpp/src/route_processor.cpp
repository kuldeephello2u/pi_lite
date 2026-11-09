#include <string>
#include <memory>

namespace aerospace {

class IFlightReceiver {
public:
    virtual ~IFlightReceiver() = default;
    virtual std::string plotCourse(const std::string& waypoint) = 0;
};

class RouteProcessor {
public:
    explicit RouteProcessor(std::shared_ptr<IFlightReceiver> receiver)
        : receiver_(std::move(receiver)) {}

    /**
     * Indirect polymorphic virtual dispatch.
     */
    std::string executeRoute(const std::string& waypoint) {
        return receiver_->plotCourse(waypoint);
    }

private:
    std::shared_ptr<IFlightReceiver> receiver_;
};

} // namespace aerospace


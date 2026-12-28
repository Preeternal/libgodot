// godot-angle-static chromium/8118.1 omits the Apple implementation used by WorkerThread.
#include <pthread.h>

namespace angle {
void SetCurrentThreadName(const char *name) {
	pthread_setname_np(name);
}
} // namespace angle

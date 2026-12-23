// Factory-UI test fixture only. Deliver an application-local event through
// sendEvent: so AppKit runs the installed monitor. No system event posting.
#import <Cocoa/Cocoa.h>
#import <CoreGraphics/CoreGraphics.h>

void test_scroll(int phase, int momentum, int delta) {
    @autoreleasepool {
        CGEventRef cg = CGEventCreateScrollWheelEvent(NULL, kCGScrollEventUnitPixel, 1, delta);
        CGEventSetIntegerValueField(cg, kCGScrollWheelEventIsContinuous, 1);
        CGEventSetIntegerValueField(cg, kCGScrollWheelEventScrollPhase, phase);
        CGEventSetIntegerValueField(cg, kCGScrollWheelEventMomentumPhase, momentum);
        NSEvent *event = [NSEvent eventWithCGEvent:cg];
        CFRelease(cg);
        [NSApp sendEvent:event];
    }
}

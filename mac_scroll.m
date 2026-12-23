// The Image Editor draws the contents. AppKit owns the entire scrolling
// gesture, including momentum, elasticity, reversal and return to rest.
#import <Cocoa/Cocoa.h>

@interface CryptoFinerScrollView : NSScrollView
@end
@implementation CryptoFinerScrollView
// Blender drives its own event loop. Avoid AppKit's nested tracking loop.
+ (BOOL)isCompatibleWithResponsiveScrolling { return NO; }
@end

@interface CryptoFinerDocument : NSView
@end
@implementation CryptoFinerDocument
- (BOOL)isFlipped { return YES; }
@end

@interface CryptoFinerScroll : NSObject
@property(strong) NSWindow *host;
@property(strong) CryptoFinerScrollView *view;
@property CGFloat scale;
@property BOOL live;
@property NSUInteger pending;
@end

@implementation CryptoFinerScroll
- (instancetype)initAt:(CGFloat)offset limit:(CGFloat)limit height:(CGFloat)height scale:(CGFloat)scale {
    if (!(self = [super init])) return nil;
    _scale = scale;
    NSRect rect = NSMakeRect(0, 0, 64, ceil(height/scale));
    _host = [[NSWindow alloc] initWithContentRect:rect styleMask:NSWindowStyleMaskBorderless
                                         backing:NSBackingStoreBuffered defer:NO];
    _host.releasedWhenClosed = NO;
    _host.ignoresMouseEvents = YES;
    _host.excludedFromWindowsMenu = YES;
    _view = [[CryptoFinerScrollView alloc] initWithFrame:rect];
    _view.hasVerticalScroller = YES;
    _view.horizontalScrollElasticity = NSScrollElasticityNone;
    _view.verticalScrollElasticity = NSScrollElasticityAutomatic;
    _view.documentView = [[CryptoFinerDocument alloc] initWithFrame:
        NSMakeRect(0, 0, 64, rect.size.height + limit/scale)];
    _host.contentView = _view;
    [_view layoutSubtreeIfNeeded];
    [_view.contentView scrollToPoint:NSMakePoint(0, offset/scale)];
    NSNotificationCenter *nc = NSNotificationCenter.defaultCenter;
    [nc addObserver:self selector:@selector(start:) name:NSScrollViewWillStartLiveScrollNotification object:_view];
    [nc addObserver:self selector:@selector(finish:) name:NSScrollViewDidEndLiveScrollNotification object:_view];
    [nc addObserver:self selector:@selector(changed:) name:NSViewBoundsDidChangeNotification object:_view.contentView];
    _view.contentView.postsBoundsChangedNotifications = YES;
    return self;
}
- (void)start:(NSNotification *)note { _live = YES; }
- (void)finish:(NSNotification *)note { _live = NO; _pending = 3; }
- (void)changed:(NSNotification *)note { _pending = 3; }
- (void)deliver:(NSEvent *)event {
    if (event.momentumPhase != NSEventPhaseNone) {
        // A detached scroll view ignores momentum addressed to another window.
        // Apply the original system deltas once to its clip view. Leave an
        // elastic return alone and never integrate or synthesize velocity.
        NSClipView *clip = _view.contentView;
        NSRect bounds = clip.bounds;
        NSRect legal = [clip constrainBoundsRect:bounds];
        if (event.scrollingDeltaY != 0 && bounds.origin.y == legal.origin.y) {
            bounds.origin.y -= event.scrollingDeltaY;
            [clip scrollToPoint:[clip constrainBoundsRect:bounds].origin];
            [_view reflectScrolledClipView:clip];
        }
    } else {
        [_view scrollWheel:event];
    }
    _pending = 3;
}
- (void)dealloc {
    [NSNotificationCenter.defaultCenter removeObserver:self];
    [_host close];
}
@end

// GHOST strips the phases before the Python keymap runs. Buffer the first
// events until Blender confirms a panel hit. Keep subsequent events on the
// same scroll view even when the pointer moves over another list.
static id monitor, resign;
static NSMutableArray<NSEvent *> *waiting;
static __weak CryptoFinerScroll *owner;
static __weak NSWindow *source;
static BOOL claimed, outside;

void cf_scroll_clear(void) {
    [waiting removeAllObjects];
    owner.live = NO;
    owner = nil;
    source = nil;
    claimed = outside = NO;
}

int cf_scroll_start(void) {
    if (!NSApp || ![NSThread isMainThread]) return 0;
    if (monitor) return 1;
    waiting = [NSMutableArray array];
    monitor = [NSEvent addLocalMonitorForEventsMatchingMask:NSEventMaskScrollWheel
                                                   handler:^NSEvent *(NSEvent *e) {
        NSEventPhase phase = e.phase;
        BOOL wheel = phase == NSEventPhaseNone && e.momentumPhase == NSEventPhaseNone;
        NSWindow *window = e.window ?: NSApp.keyWindow;
        if (wheel || (phase & NSEventPhaseBegan) || source != window) {
            cf_scroll_clear();
            source = window;
        }
        if (outside || (phase & NSEventPhaseMayBegin)) return e;
        if (claimed) {
            [owner deliver:e];
        } else if (waiting.count < 32) {
            [waiting addObject:e];
        } else {
            [waiting removeAllObjects];
            outside = YES;
        }
        return e;
    }];
    if (!monitor) return 0;
    resign = [NSNotificationCenter.defaultCenter
        addObserverForName:NSWindowDidResignKeyNotification object:nil queue:nil
        usingBlock:^(NSNotification *note) {
            if (note.object == source) cf_scroll_clear();
        }];
    return 1;
}

void cf_scroll_stop(void) {
    if (monitor) [NSEvent removeMonitor:monitor];
    if (resign) [NSNotificationCenter.defaultCenter removeObserver:resign];
    monitor = resign = nil;
    cf_scroll_clear();
    waiting = nil;
}

void cf_scroll_outside(void) {
    if (!claimed && waiting.count) {
        [waiting removeAllObjects];
        outside = YES;
    }
}

int cf_scroll_claimed(void) { return outside ? -1 : claimed; }

void *cf_scroll_create(double pixels, double limit, double height) {
    if (![NSThread isMainThread] || !NSApp || !waiting.count) return NULL;
    @autoreleasepool {
        CGFloat scale = source.backingScaleFactor ?: NSScreen.mainScreen.backingScaleFactor;
        return (__bridge_retained void *)[[CryptoFinerScroll alloc]
            initAt:pixels limit:limit height:height scale:scale ?: 1.];
    }
}

int cf_scroll_route(void *ptr) {
    @autoreleasepool {
        CryptoFinerScroll *scroll = (__bridge CryptoFinerScroll *)ptr;
        if (!waiting.count) return 0;
        // A non-scrolling panel owns the entire gesture with a nil receiver.
        owner = scroll;
        claimed = YES;
        if (scroll) for (NSEvent *event in waiting) [scroll deliver:event];
        [waiting removeAllObjects];
        return 1;
    }
}

int cf_scroll_sample(void *ptr, double *pixels) {
    @autoreleasepool {
        CryptoFinerScroll *scroll = (__bridge CryptoFinerScroll *)ptr;
        *pixels = scroll.view.contentView.bounds.origin.y * scroll.scale;
        if (scroll.pending) scroll.pending--;
        return scroll.live || scroll.pending;
    }
}

void cf_scroll_release(void *ptr) {
    @autoreleasepool {
        if (!ptr) return;
        if ([NSThread isMainThread]) CFRelease(ptr);
        else dispatch_async(dispatch_get_main_queue(), ^{ CFRelease(ptr); });
    }
}

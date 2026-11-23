#include <sstream>
#include <cstdlib>
#include <cstring>
#include <csignal>
#include <unistd.h>
#include <vector>
#include <algorithm>
#include "afx/sdlapp.hpp"
#include "device/mouse.hpp"
#include "device/keyboard.hpp"
#include "device/eventq.hpp"
#include "device/time.hpp"
#include "device/timer.hpp"

#include "recorder/recorder.hpp"
#include <SDL2/SDL.h>

// In-app crash diagnostics. The game runs release/-DPRODUCTION (network logging
// compiled out) and some crashes (or a parent SIGKILL) never produce an OS crash
// report, so we dump a symbolic backtrace straight to stderr, which the run logs
// capture. execinfo is available on macOS/Linux; skipped on the mingw cross-build.
#if defined(__APPLE__) || defined(__linux__)
#include <execinfo.h>
#define MACH_HAVE_EXECINFO 1
#endif

namespace
{
    // Async-signal-safe: only write() of constant strings + backtrace_symbols_fd().
    void machDumpBacktrace( const char* reason )
    {
        write( STDERR_FILENO, "\n[CRASH] ", 9 );
        if( reason )
            write( STDERR_FILENO, reason, strlen( reason ) );
        write( STDERR_FILENO, " - backtrace:\n", 14 );
    #ifdef MACH_HAVE_EXECINFO
        void* frames[64];
        int count = backtrace( frames, 64 );
        backtrace_symbols_fd( frames, count, STDERR_FILENO );
    #endif
    }

    void machSignalHandler( int sig )
    {
        const char* name = "signal";
        switch( sig )
        {
            case SIGSEGV: name = "SIGSEGV"; break;
            case SIGABRT: name = "SIGABRT"; break;
            case SIGBUS:  name = "SIGBUS";  break;
            case SIGILL:  name = "SIGILL";  break;
            case SIGFPE:  name = "SIGFPE";  break;
        }
        machDumpBacktrace( name );

        // Restore the default handler and re-raise so the OS still writes its own
        // report (and the exit status reflects the real fault).
        signal( sig, SIG_DFL );
        raise( sig );
    }

    void machInstallCrashHandler()
    {
        signal( SIGSEGV, machSignalHandler );
        signal( SIGABRT, machSignalHandler );
        signal( SIGBUS,  machSignalHandler );
        signal( SIGILL,  machSignalHandler );
        signal( SIGFPE,  machSignalHandler );
    }
}

namespace
{
    // MACH_CLICKS="<secs>:<x>,<y>;..." (hidden test runs only): scripted left clicks at game
    // display coordinates, timed on a DevTimer started with the core loop (so MACH_RATE scales
    // it). Each click moves the cursor, presses on a later frame and releases at least 150 ms
    // of real time after that, so the GUI sees each step on its own frame. The core loop
    // passes the press and release to DevMouse::wm_button like a real click, which also sets
    // the button state the GUI polls with leftButton(). An entry "<secs>:key=<scancode>" presses
    // and releases a key instead (scan codes as in DevSdlKeyboard, e.g. 0x1B for "]"), passed
    // to DevSdlKeyboard::wm_key like a real key. Does nothing when the variable is unset.
    class ScriptedClicks
    {
    public:
        ScriptedClicks()
        :   next_( 0 ),
            state_( WAITING ),
            active_( false ),
            x_( 0 ),
            y_( 0 ),
            pressTicks_( 0 ),
            cyclesSinceStep_( 0 ),
            key_( 0 )
        {
            parse( getenv( "MACH_CLICKS" ) );
        }

        // Call once per pass of the core loop, before the app's cycle. Returns true with the
        // button event in *pEvent when one is due, and *pIsKey saying whether it is a key; the
        // caller passes it to DevSdlKeyboard::wm_key or DevMouse::wm_button (only AfxSdlApp
        // may) and must run the app this pass.
        bool update( DevButtonEvent* pEvent, bool* pIsKey )
        {
            *pIsKey = false;
            if( clicks_.empty() )
                return false;

            bool queuedEvent = false;
            switch( state_ )
            {
                case WAITING:
                    if( next_ < clicks_.size() and timer_.timeNoRecord() >= clicks_[ next_ ].time_
                        and clicks_[ next_ ].key_ != 0 )
                    {
                        // A key: press now, release like a click's button.
                        key_ = clicks_[ next_ ].key_;
                        *pEvent = keyEvent( true );
                        *pIsKey = true;
                        pressTicks_ = SDL_GetTicks();
                        cyclesSinceStep_ = 0;
                        state_ = PRESSED;
                        queuedEvent = true;
                    }
                    else if( next_ < clicks_.size() and timer_.timeNoRecord() >= clicks_[ next_ ].time_ )
                    {
                        key_ = 0;
                        active_ = true;
                        x_ = clicks_[ next_ ].x_;
                        y_ = clicks_[ next_ ].y_;
                        cyclesSinceStep_ = 0;
                        state_ = MOVED;
                    }
                    break;

                case MOVED:
                    if( cyclesSinceStep_ > 0 )
                    {
                        *pEvent = buttonEvent( true );
                        pressTicks_ = SDL_GetTicks();
                        cyclesSinceStep_ = 0;
                        state_ = PRESSED;
                        queuedEvent = true;
                    }
                    break;

                case PRESSED:
                    if( cyclesSinceStep_ > 0 and SDL_GetTicks() - pressTicks_ >= 150 )
                    {
                        *pIsKey = key_ != 0;
                        *pEvent = key_ != 0 ? keyEvent( false ) : buttonEvent( false );
                        ++next_;
                        state_ = WAITING;
                        queuedEvent = true;
                    }
                    break;
            }

            // Hold the cursor on the scripted point so hit-testing sees it until the next click.
            // The mouse scale is 1, so the stored position is exactly (x,y).
            if( active_ )
                DevMouse::instance().position( x_, y_ );

            return queuedEvent;
        }

        void appCycled()
        {
            ++cyclesSinceStep_;
        }

    private:
        struct Click
        {
            double  time_;
            int     x_;
            int     y_;
            int     key_;   // 0 for a mouse click
        };

        static bool earlier( const Click& a, const Click& b )
        {
            return a.time_ < b.time_;
        }

        void parse( const char* pSpec )
        {
            if( pSpec == NULL )
                return;

            const char* pC = pSpec;
            while( *pC != '\0' )
            {
                char* pEnd = NULL;
                Click click;
                click.x_ = click.y_ = click.key_ = 0;
                click.time_ = strtod( pC, &pEnd );
                bool ok = pEnd != pC and *pEnd == ':';
                bool isKey = false;
                if( ok and strncmp( pEnd + 1, "key=", 4 ) == 0 )
                {
                    isKey = true;
                    pC = pEnd + 5;
                    click.key_ = (int)strtol( pC, &pEnd, 0 );
                    ok = pEnd != pC and click.key_ > 0;
                }
                else if( ok )
                {
                    pC = pEnd + 1;
                    click.x_ = (int)strtol( pC, &pEnd, 10 );
                    ok = pEnd != pC and *pEnd == ',';
                }
                if( ok and not isKey )
                {
                    pC = pEnd + 1;
                    click.y_ = (int)strtol( pC, &pEnd, 10 );
                    ok = pEnd != pC;
                }
                if( ok )
                    clicks_.push_back( click );
                else
                    std::cerr << "MACH_CLICKS: cannot parse \"" << pSpec << "\"" << std::endl;

                // On to the next entry, or stop at a bad one.
                if( not ok )
                    break;
                pC = pEnd;
                while( *pC == ';' or *pC == ' ' )
                    ++pC;
            }

            std::stable_sort( clicks_.begin(), clicks_.end(), earlier );
        }

        // Built like AfxSdlApp::dispatchMouseEvent's, but at the scripted point rather than
        // the OS cursor's.
        DevButtonEvent buttonEvent( bool pressed ) const
        {
            const DevButtonEvent::Action act = pressed ? DevButtonEvent::PRESS : DevButtonEvent::RELEASE;
            const double time = DevTime::instance().resolution() * SDL_GetTicks();
            return DevButtonEvent( DevKey::LEFT_MOUSE, act, false, false, false, false, time, x_, y_, 1 );
        }

        // Built like AfxSdlApp::dispatchKeybrdEvent's, with no modifier keys.
        DevButtonEvent keyEvent( bool pressed ) const
        {
            const DevButtonEvent::Action act = pressed ? DevButtonEvent::PRESS : DevButtonEvent::RELEASE;
            const double time = DevTime::instance().resolution() * SDL_GetTicks();
            return DevButtonEvent( _STATIC_CAST( DevButtonEvent::ScanCode, key_ ), act, false, false, false, false,
                                   time, x_, y_, 1 );
        }

        enum State { WAITING, MOVED, PRESSED };

        std::vector< Click >    clicks_;
        size_t                  next_;
        State                   state_;
        bool                    active_;
        int                     x_;
        int                     y_;
        Uint32                  pressTicks_;
        size_t                  cyclesSinceStep_;
        int                     key_;   // the key being pressed, 0 for a click
        DevTimer                timer_;
    };
}

// Exposed for the top-level catch and ALWAYS_ASSERT (see base/error.cpp).
void machLogCrashBacktrace( const char* reason )
{
    machDumpBacktrace( reason );
}

AfxSdlApp::AfxSdlApp():
finished_(false),
finishing_(false)
{
}

AfxSdlApp::~AfxSdlApp()
{}

int main(int argc, char* argv[])
{
    machInstallCrashHandler();

    Diag::instance();

    try
    {
        AfxSdlApp::sdlInstance().initialise(argc, argv);
        return AfxApp::abstractInstance().run();
    }
    catch( const std::exception& e )
    {
        std::cerr << "[CRASH] uncaught std::exception: " << e.what() << std::endl;
        machLogCrashBacktrace( "uncaught std::exception" );
        SDL_ShowSimpleMessageBox(SDL_MESSAGEBOX_ERROR,
                                 "Crash",
                                 "A fatal error has occurred, application will be terminated.",
                                 NULL);
        return -1;
    }
    catch(...)
    {
        machLogCrashBacktrace( "uncaught unknown exception" );
        SDL_ShowSimpleMessageBox(SDL_MESSAGEBOX_ERROR,
                                 "Crash",
                                 "A fatal error has occurred, application will be terminated.",
                                 NULL);
        return -1;
    }
}

void AfxSdlApp::finish()
{
    // Make multiple finish calls benign.
	if (not isFinished())
	{
		finishing_ = true;
		finished_ = true;
		SDL_Quit();
	}
}

bool AfxSdlApp::isFinished() const
{
    return finished_;
}


void AfxSdlApp::testPrint(const char*) const
{
}

void AfxSdlApp::initialise(int argc, char* argv[])
{
    AfxInvokeArgs args;
    // start from second arg
	for (int i = 1; i < argc; ++i)
	{
		args.push_back(argv[i]);
	}

	setArgs(args);
}

bool AfxSdlApp::OSStartup ()
{
    // MACH_HEADLESS=1 runs the game for unattended tests: the window is never shown and
    // the process stays a background app, so it cannot take focus from whatever is on
    // screen. The GL context still works on the hidden window.
    const bool headless = getenv( "MACH_HEADLESS" ) != NULL;
    if( headless )
        SDL_SetHint( SDL_HINT_MAC_BACKGROUND_APP, "1" );

    // Create window
    SDL_Init(SDL_INIT_VIDEO);

	// Allow the window position to be pinned via env vars so multiple instances on one
	// machine don't stack exactly on top of each other (both otherwise centre). Unset =
	// centred, as before.
	int winX = SDL_WINDOWPOS_CENTERED;
	int winY = SDL_WINDOWPOS_CENTERED;
	if( const char* pX = getenv( "MACH_WIN_X" ) )
		winX = atoi( pX );
	if( const char* pY = getenv( "MACH_WIN_Y" ) )
		winY = atoi( pY );

	pWindow_ = SDL_CreateWindow( name().c_str(),
		winX, winY,
		640, 480, // initial width and height
		headless ? ( SDL_WINDOW_OPENGL | SDL_WINDOW_HIDDEN )
		         : ( SDL_WINDOW_INPUT_FOCUS | SDL_WINDOW_OPENGL | SDL_WINDOW_SHOWN ) );

	if (pWindow_ == NULL)
	{
		std::cerr << "Error: can't create window: " << SDL_GetError() << std::endl;
		return false;
	}

    // Can this method fail?
	return true;
}

void AfxSdlApp::OSShutdown()
{
    SDL_Quit();
}


void AfxSdlApp::coreLoop()
{
    bool callApp = true;

    // Frame limiter. Previously the loop ran flat out (SysWindowsAPI::sleep was a no-op),
    // pegging a CPU core at 100%, heating the machine and starving the OS network stack so
    // ENet servicing became uneven. Game speed is wall-clock driven, so capping the render
    // rate does not change how fast the game plays - it only bounds max FPS and frees the
    // CPU, which also steadies network polling. 60 FPS keeps input smooth (the sim itself
    // targets ~33 FPS internally).
    // A headless test run draws to a hidden window, so it only needs enough frames to
    // keep the sim ticking; a low cap keeps it from competing for the CPU and GPU.
    const Uint32 maxFrameRate = getenv( "MACH_HEADLESS" ) != NULL ? 15 : 60;
    const Uint32 minFrameMs = 1000 / maxFrameRate;
    Uint32 lastFrameMs = SDL_GetTicks();

    ScriptedClicks scriptedClicks;

    while (not isFinished())
    {
        // Check for messages in the queue.
        SDL_Event ev;
        if(SDL_PollEvent(&ev))
        {
            //If any message other than key down or mouse move, ensure we
            //call the application
            if( ev.type != SDL_KEYDOWN and ev.type != SDL_KEYUP and ev.type != SDL_MOUSEMOTION )
            {
                callApp = true;
            }
            if (ev.type == SDL_QUIT)
            {
                // When should this be set?  I assume that there could be outstanding
				// messages in the queue when PostQuitMessage is called.  Therefore,
				// the program may be viewed as still running until SDL_QUIT is
				// processed and GetMessage returns false.
                finished_ = true;
            }
            else
            {
                dispatchEvent (&ev);
            }
            //if (ev.type == SDL_WINDOWEVENT && ev.window.event == SDL_WINDOWEVENT_SIZE_CHANGED)
                //onResize(ev.window.data1, ev.window.data2);

            //If we haven't yet decided to call the app, don't call it if there
            //are any keyboard messages still in the queue
            if( not callApp )
            {
                callApp = not SDL_PollEvent(&ev);
                if(not callApp) dispatchEvent(&ev);
            }
        }
        else
            callApp = true; //No messages waiting

        DevButtonEvent scriptedEvent;
        bool scriptedKey = false;
        if( scriptedClicks.update( &scriptedEvent, &scriptedKey ) )
        {
            RecRecorder::instance().recordingAllowed( false );
            if( scriptedKey )
                DevSdlKeyboard::sdlInstance().wm_key( scriptedEvent );
            else
                DevMouse::instance().wm_button( scriptedEvent );
            RecRecorder::instance().recordingAllowed( true );
            callApp = true;
        }

        // Let the client app do its thing.
		// Note: this main loop will continue until SDL_QUIT is processed,
		// however, the client's loopCycle() method will not be called
		// after finishing_ is set by AfxWin95App::finish().
        if (callApp && !finished_ && !finishing_)
        {
			loopCycle();
            scriptedClicks.appCycled();
            callApp = false;

            //Sleep off the remainder of the frame budget instead of spinning.
            const Uint32 now = SDL_GetTicks();
            const Uint32 elapsed = now - lastFrameMs;
            if( elapsed < minFrameMs )
                SDL_Delay( minFrameMs - elapsed );
            lastFrameMs = SDL_GetTicks();
        }
    }


	NEIL_STREAM( "Finished app" << std::endl );
	POST(isFinished());
}

void AfxSdlApp::dispatchEvent(SDL_Event* event)
{
    RecRecorder::instance().recordingAllowed( false );
    switch ( event->type )
    {
        case SDL_WINDOWEVENT:
            if (!finished_ && !finishing_)
                updateDisplay();
            break;

        case SDL_MOUSEMOTION:
            int x, y; SDL_GetMouseState( &x, &y );
            DevMouse::instance().position(x, y);
            break;

        case SDL_MOUSEBUTTONUP:
            dispatchMouseEvent(event, false);
            break;

        case SDL_MOUSEBUTTONDOWN:
            dispatchMouseEvent(event, true);
            break;

        case SDL_KEYUP:
            dispatchKeybrdEvent(event, false);
            break;

        case SDL_KEYDOWN:
            dispatchKeybrdEvent(event, true);
            break;

        case SDL_TEXTINPUT:
            dispatchCharEvent(event);
            break;
        
        case SDL_FINGERUP:
            dispatchTouchEvent(event, false);
            break;
            
        case SDL_FINGERDOWN:
            dispatchTouchEvent(event, true);
            break;
    }
    RecRecorder::instance().recordingAllowed( true );
}

void AfxSdlApp::dispatchMouseEvent( SDL_Event* event, bool pressed )
{
    uint8 button = event->button.button;
    PRE(button >= 1 && button <= 3);

	// The argument is a bool so that we don't need the definition of
	// DevButtonEvent in this class's header file.  Decode the bool.
	const DevButtonEvent::Action act = (pressed)? DevButtonEvent::PRESS: DevButtonEvent::RELEASE;

	// Get the position of the cursor at the time of the event.
	const DevMouse::Position pos = DevMouse::instance().getMessagePos();
	const int x = pos.first;
	const int y = pos.second;

	// Get the states of the modifiers keys at the time of the event.
	const Uint8* kStates = SDL_GetKeyboardState(NULL);
	const bool shift = kStates[SDL_SCANCODE_LSHIFT] || kStates[SDL_SCANCODE_RSHIFT];
	const bool ctrl  = kStates[SDL_SCANCODE_LCTRL] || kStates[SDL_SCANCODE_RCTRL];
	const bool alt   = kStates[SDL_SCANCODE_LALT] || kStates[SDL_SCANCODE_RALT];

	// Get the message's time.
	const double time = DevTime::instance().resolution() * event->button.timestamp;

	// Decode wParam and lParam.
	const DevButtonEvent::ScanCode code = (button == 1)? DevKey::LEFT_MOUSE: DevKey::RIGHT_MOUSE;
	const bool previous = 0;
	const size_t repeats = 1;

	const DevButtonEvent ev(code, act, previous, shift, ctrl, alt, time, x,y, repeats);
	DevMouse::instance().wm_button(ev);
}

void AfxSdlApp::dispatchKeybrdEvent( SDL_Event* event, bool pressed )
{
    // The argument is a bool so that we don't need the definition of
	// DevButtonEvent in this class's header file.  Decode the bool.
	const DevButtonEvent::Action act = (pressed)? DevButtonEvent::PRESS: DevButtonEvent::RELEASE;

	// Get the position of the cursor at the time of the event.
	const DevMouse::Position pos = DevMouse::instance().getMessagePos();
	const int x = pos.first;
	const int y = pos.second;

	// Get the states of the modifiers keys at the time of the event.
	const Uint8* kStates = SDL_GetKeyboardState(NULL);
	const bool shift = kStates[SDL_SCANCODE_LSHIFT] || kStates[SDL_SCANCODE_RSHIFT];
	const bool ctrl  = kStates[SDL_SCANCODE_LCTRL] || kStates[SDL_SCANCODE_RCTRL];
	const bool alt   = kStates[SDL_SCANCODE_LALT] || kStates[SDL_SCANCODE_RALT];

	// Get the message's time.
	const double time = DevTime::instance().resolution() * event->key.timestamp;

	const DevButtonEvent::ScanCode code = _STATIC_CAST(DevButtonEvent::ScanCode,
                        DevSdlKeyboard::scanCodeToKeyNumMap[event->key.keysym.scancode]);
	const bool previous = false;
	const ushort rpt = event->key.repeat+1;

	const DevButtonEvent ev(code, act, previous, shift, ctrl, alt, time, x,y, rpt);
	DevSdlKeyboard::sdlInstance().wm_key(ev);
}

void AfxSdlApp::dispatchCharEvent( SDL_Event* event)
{
    // Just default these values. We're not interested in them when it's a char event.
	const bool shift = false;
	const bool ctrl  = false;
	const bool alt   = false;
	const bool previous = false;
	const ushort rpt = 1;
	const DevButtonEvent::ScanCode code = DevKey::KEY_A;
	const DevButtonEvent::Action act = DevButtonEvent::PRESS;

	// Get the position of the cursor at the time of the event.
	const DevMouse::Position pos = DevMouse::instance().getMessagePos();
	const int x = pos.first;
	const int y = pos.second;

	// Get the message's time.
	const double time = DevTime::instance().resolution() * event->text.timestamp;

	const DevButtonEvent ev(code, act, previous, shift, ctrl, alt, time, x,y, rpt, (char)*(event->text.text) );

	DEBUG_STREAM( DIAG_NEIL, "char event " << (char)*(event->text.text) << std::endl );

	DevSdlKeyboard::sdlInstance().wm_char(ev);
}

void AfxSdlApp::dispatchTouchEvent( SDL_Event* event, bool pressed )
{
	// The argument is a bool so that we don't need the definition of
	// DevButtonEvent in this class's header file.  Decode the bool.
	const DevButtonEvent::Action act = (pressed)? DevButtonEvent::PRESS: DevButtonEvent::RELEASE;

	// Get the position of the cursor at the time of the event.
	const DevMouse::Position pos = DevMouse::instance().getMessagePos();
	const int x = pos.first;
	const int y = pos.second;

	// Get the states of the modifiers keys at the time of the event.
	const Uint8* kStates = SDL_GetKeyboardState(NULL);
	const bool shift = kStates[SDL_SCANCODE_LSHIFT] || kStates[SDL_SCANCODE_RSHIFT];
	const bool ctrl  = kStates[SDL_SCANCODE_LCTRL] || kStates[SDL_SCANCODE_RCTRL];
	const bool alt   = kStates[SDL_SCANCODE_LALT] || kStates[SDL_SCANCODE_RALT];

	// Get the message's time.
	const double time = DevTime::instance().resolution() * event->tfinger.timestamp;

	// Decode wParam and lParam.
	const DevButtonEvent::ScanCode code = DevKey::LEFT_MOUSE;
	const bool previous = 0;
	const size_t repeats = 1;

	const DevButtonEvent ev(code, act, previous, shift, ctrl, alt, time, x,y, repeats);
	DevMouse::instance().wm_button(ev);
}

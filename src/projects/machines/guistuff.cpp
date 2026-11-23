#include <cstdio>
#include <cstdlib>
#include "machines/sdlapp.hpp"
#include "world4d/scenemgr.hpp"
#include "render/device.hpp"
#include "gui/manager.hpp"
#include "machgui/startup.hpp"
#include "machgui/messbrok.hpp"
#include "machgui/strtdata.hpp"
#include "machgui/database.hpp"
#include "machgui/dbplanet.hpp"
#include "machgui/dbscenar.hpp"
#include "machgui/dbsystem.hpp"
#include "machlog/network.hpp"
#include "machlog/aitelem.hpp"
#include "machlog/spawntest.hpp"
#include "machlog/aibrain.hpp"
#include "network/netnet.hpp"
#include "recorder/recorder.hpp"
#include "device/timer.hpp"
#include "device/eventq.hpp"
#include "machines/scrndump.hpp"
#include "sim/manager.hpp"
#include "system/winapi.hpp"


void debugTiming( const char*, bool );
void MachGuiConstructCommandPreviewCoverTest();

void SDLApp::cleanUpGui()
{
	// Quitting with a game still loaded (window closed mid-game, MACH_RUN_TIME) must
	// unload it while the scene still exists; otherwise the planet is torn down by
	// static destructors at exit, after the scene is gone, and the process segfaults.
	if( MachLogAITelemetry::enabled() )
		MachLogAITelemetry::instance().endMatch( "quit" );

	if( pStartupScreens_ )
		pStartupScreens_->unloadGame();

	_DELETE( pStartupScreens_ );
	pStartupScreens_ = NULL;
}

void SDLApp::initialiseGui( StartedFromLobby startedFromLobby, BaseProgressReporter* pReporter )
{
	HAL_STREAM("SDLApp::initialiseGui\n" );
	RenSurface backBuf = manager_->pDevice()->backSurface();

	HAL_STREAM("SDLApp::initialiseGui set backbuffer\n" );
	Gui::backBuffer( backBuf );

	HAL_STREAM("SDLApp::initialiseGui new MachGuiStartupScreens\n" );
	pStartupScreens_ = _NEW( MachGuiStartupScreens( manager_, pRoot_, pReporter ) );
	if( startedFromLobby == LOBBY_START )
	{
		//have to verify that the system really is in a lobbied state and doesn't just think it is.
		if( NetNetwork::instance().isLobbiedGame() )
		{
			pStartupScreens_->startupData()->playerName( NetNetwork::instance().localPlayerName() );
			if( MachLogNetwork::instance().isNodeLogicalHost() )
			{
				pStartupScreens_->startupData()->hostGame( true );
			}
			else
			{
				pStartupScreens_->startupData()->hostGame( false );
				// Send join message so that host can update availablePlayers list etc.
				pStartupScreens_->messageBroker().sendJoinMessage( pStartupScreens_->startupData()->playerName(), pStartupScreens_->startupData()->uniqueMachineNumber() );
			}
			// Initialise multiplayer settings ( assumes at least 1 planet and 1 scenario in Small map size ).
			MachGuiDbSystem& system = MachGuiDatabase::instance().multiPlayerSystem( MachGuiDatabase::SMALL );
			MachGuiDbPlanet& planet = system.planet( 0 );
			MachGuiDbScenario& scenario = planet.scenario( 0 );
			pStartupScreens_->startupData()->scenario( &scenario );
			pStartupScreens_->switchContext( MachGuiStartupScreens::CTX_IMREADY );
		}
	}

	HAL_STREAM("SDLApp::initialiseGui complete\n" );
}

void SDLApp::updateGui()
{
	debugTiming("D3Dapp:: update gui", true );

	pStartupScreens_->updateGui();

	debugTiming("D3Dapp:: update gui complete", false );
}

void SDLApp::displayGui()
{
	debugTiming("D3Dapp:: display gui", true );

	pStartupScreens_->displayGui();

	debugTiming("D3Dapp:: display gui complete", false );
}

void SDLApp::checkFinishApp()
{
	if ( pStartupScreens_->finishApp() )
		finish();
}

//  TBD: The display of recorder info should be on a keypush somewhere.
static bool displayRecorderInfo()
{
    static bool result = not( getenv( "cb_recorder_display" ) and
//      ( stricmp( getenv( "cb_recorder_display" ), "off" ) == 0 ) );
      ( strcasecmp( getenv( "cb_recorder_display" ), "off" ) == 0 ) );

    return result;
}

// Update the display.
void SDLApp::loopCycle()
{
    if( displayRecorderInfo() )
    {
        if( RecRecorder::instance().state() != RecRecorder::INACTIVE )
            RenDevice::current()->out() << RecRecorder::instance() << std::endl;

        if( RecRecorder::instance().state() == RecRecorder::PLAYING )
            RenDevice::current()->out() << SimManager::instance().currentTime() << std::endl;
    }

    //Prevent processing before clientStartup() call
    if( not initialised_ )
        return;

	checkFinishApp();

	// MACH_RUN_TIME=<secs>: quit by ourselves after that long, so unattended runs (crash
	// repro, headless tests) end without anyone closing the window. Counted on the app
	// timer, so MACH_RATE shortens the real time taken.
	if( runTime_ > 0 and finishTimer_.time() >= runTime_ )
	{
		if( MachLogAITelemetry::enabled() )
			MachLogAITelemetry::instance().endMatch( "run_time" );
		finish();
	}

	// MACH_RUN_SIM_TIME=<secs>: quit once the logged match reaches that simulation time, so a
	// headless test on a fixed-step clock (MACH_SIM_STEP) plays the same game time however
	// long the machine takes. Needs the AI telemetry log (MACH_AI_LOG / MACH_DEV) for the match.
	static const double runSimTime = getenv( "MACH_RUN_SIM_TIME" ) ? atof( getenv( "MACH_RUN_SIM_TIME" ) ) : 0.0;
	if( runSimTime > 0 and MachLogAITelemetry::enabled() and MachLogAITelemetry::instance().matchOpen()
		and SimManager::instance().currentTime() >= runSimTime )
	{
		MachLogAITelemetry::instance().endMatch( "run_time" );
		finish();
	}

	// Placement-preview cover check (MACH_PREVIEW_COVER_TEST=1 only; machgui/cmdconst.cpp).
	MachGuiConstructCommandPreviewCoverTest();

	// Stability-test hook: spawn every machine kind for one AI (MACH_SPAWN_TEST=1 only).
	if( MachLogSpawnTest::enabled() )
		MachLogSpawnTest::update();

	// Dev mode: the AI log's snapshots, and one line per AI on screen (MACH_DEV=1 only).
	if( MachLogAITelemetry::enabled() )
	{
		MachLogAITelemetry::instance().update();
		// The GUI only queues events for the keys it lists (GuiManager's scanCodes()); add the
		// fast-forward keys ] [ \ (handled in MachInGameScreen::doHandleKeyEvent) in dev mode only.
		static bool speedKeysQueued = false;
		if( MachLogAITelemetry::devMode() and not speedKeysQueued )
		{
			DevEventQueue::instance().queueEvents( _STATIC_CAST( DevEventQueue::ScanCode, 0x1B ) );
			DevEventQueue::instance().queueEvents( _STATIC_CAST( DevEventQueue::ScanCode, 0x1A ) );
			DevEventQueue::instance().queueEvents( _STATIC_CAST( DevEventQueue::ScanCode, 0x2B ) );
			speedKeysQueued = true;
		}

		if( MachLogAITelemetry::devMode() and MachLogAITelemetry::instance().matchOpen() )
		{
			RenDevice::current()->out() << "Speed " << SimManager::instance().speed()
				<< "x   ] faster   [ slower   \\ normal" << std::endl;
			RenDevice::current()->out() << MachLogAIBrain::devOverlayText();
		}
	}

	MachScreenDumper::instance().update();

	pStartupScreens_->loopCycle();

	MachScreenDumper::instance().dump();
}

void SDLApp::activateGui()
{
	if ( pStartupScreens_ )
		pStartupScreens_->activate();
}




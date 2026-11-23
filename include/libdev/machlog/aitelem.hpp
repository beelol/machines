/*
 * A I T E L E M . H P P
 * (c) Charybdis Limited, 1998. All Rights Reserved
 */

/*
    MachLogAITelemetry

    Dev-mode log of what the skirmish AIs see, decide and do, as JSON Lines in the format
    of tools/ai-viewer/SCHEMA.md. On only when MACH_AI_LOG=<path> is set, or MACH_DEV=1
    (then ai-log.jsonl in MACH_STATE_DIR, else the current directory). Otherwise every
    entry point returns at once; callers test enabled() before building any text.

    Nothing here feeds back into the game: it only reads.
*/

#ifndef _MACHLOG_AITELEM_HPP
#define _MACHLOG_AITELEM_HPP

#include <cstdio>

#include "base/base.hpp"
#include "stdlib/string.hpp"
#include "mathex/mathex.hpp"
#include "phys/phys.hpp"
#include "machphys/machphys.hpp"
#include "machlog/machlog.hpp"

struct MachLogAISensors;
class MachLogAISensorReader;
class MachLogAIController;
class MachActor;

class MachLogAITelemetry
{
public:
	static MachLogAITelemetry& instance();

	// Cheap: the environment is read once.
	static bool enabled();
	// MACH_DEV=1.
	static bool devMode();

	static const char* raceName( MachPhys::Race );
	static const char* defConName( MachLog::DefCon );

	// A match was loaded (new or saved): start the log again with its meta line.
	void beginMatch( const string& scenarioName, const string& planetName );
	// The match ended: reason "run_time", "quit" or "unloaded". Later calls do nothing.
	void endMatch( const char* reason );
	bool matchOpen() const;

	void tick( MachPhys::Race, const char* state, PhysAbsoluteTime since, const string& goal,
			   const MachLogAISensors&, bool militaryHold, bool attackGateOpen, MachLog::DefCon );
	// An ORIGINAL AI's tick: the same sensors, read here, state "ORIGINAL".
	void originalTick( const MachLogAIController& );
	// rule: the transition's index in the meta line's fsm.transitions.
	void transition( MachPhys::Race, const char* from, const char* to, const string& why, int rule );
	void decision( MachPhys::Race, const char* kind, const string& text );
	void decision( MachPhys::Race, const char* kind, const string& text, MATHEX_SCALAR x, MATHEX_SCALAR y );

	// Once per frame: writes a snapshot when one is due.
	void update();

	// Something of victimRace was destroyed by killerRace (MachLogRaces::actorDestroyedScoreAdjust).
	// Tallied per pair (machines, constructions, their cost) for the tick lines' kill sensors.
	void noteDestroyed( MachPhys::Race killerRace, MachPhys::Race victimRace, const MachActor& victim );

private:
	MachLogAITelemetry();
	~MachLogAITelemetry();
	MachLogAITelemetry( const MachLogAITelemetry& );
	MachLogAITelemetry& operator =( const MachLogAITelemetry& );

	void writeLine( const string& );
	void writeMeta( const string& scenarioName, const string& planetName );
	void writeSnapshot();
	string timeText() const;

	string					path_;
	FILE*					pFile_;
	bool					matchOpen_;
	PhysAbsoluteTime		matchStartTime_;
	PhysAbsoluteTime		nextSnapshotTime_;
	PhysRelativeTime		snapshotInterval_;
	int						raceIndex_[ MachPhys::N_RACES ];	// index in meta.races, -1 if absent
	MachLogAISensorReader*	pOriginalReaders_[ MachPhys::N_RACES ];
	// [killer][victim]: machines, constructions and cost destroyed this match.
	int						killedMachines_[ MachPhys::N_RACES ][ MachPhys::N_RACES ];
	int						killedConstructions_[ MachPhys::N_RACES ][ MachPhys::N_RACES ];
	double					killedValue_[ MachPhys::N_RACES ][ MachPhys::N_RACES ];
	void resetKills();
	// ",\"killM_<RACE>\":n,\"killC_<RACE>\":n,\"killV_<RACE>\":cost" for every other race in the match.
	string killSensors( MachPhys::Race ) const;
};

#endif

/* End AITELEM.HPP **************************************************/

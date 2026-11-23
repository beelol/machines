/*
 * S P A W N T E S T . H P P
 * (c) Charybdis Limited, 1998. All Rights Reserved
 */

/*
    MachLogSpawnTest

    Dev hook for stability tests, on only with MACH_SPAWN_TEST=1 (callers test enabled()
    first; with the variable unset nothing here runs).

    Once a match is running, gives the first AI race one machine of every kind the engine
    defines in data/global.rst (every type, subtype, hardware level and weapon combo), on
    free ground near its pod, and orders each to move about 60 m. MACH_SPAWN_CHECK_SECS
    game-seconds later (default 60) it prints one "[SPAWN]" line per machine to stderr
    (moved / STUCK / DEAD) and a "[SPAWN] summary" line. Hardware levels that MachPhysLevels
    accepts but global.rst does not list are printed as skipped.
*/

#ifndef _MACHLOG_SPAWNTEST_HPP
#define _MACHLOG_SPAWNTEST_HPP

class MachLogSpawnTest
{
public:
	// MACH_SPAWN_TEST=1; read once.
	static bool enabled();

	// A match was loaded (MachLogRaces::loadGame); spawning waits for the first update().
	static void matchLoaded();

	// Once per frame while a match may be running.
	static void update();
};

#endif

/* End SPAWNTEST.HPP ************************************************/

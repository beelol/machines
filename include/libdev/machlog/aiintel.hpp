/*
 * A I I N T E L . H P P
 * (c) Charybdis Limited, 1998. All Rights Reserved
 */

/*
    MachLogAIIntel

    A tiered AI's picture of each hostile race: army strength, defences around its base,
    economy, where its base is and how far, and (unless the tier only counts) what its army and
    defences are made of. Strength is the game's own measure, MachActor::militaryStrength()
    (cost x hit point ratio; 0 for an unfinished turret or an ICBM silo).

    How true the picture is follows the tier's INTEL_MODE:
      FULL     every race, refreshed every brain tick;
      DELAYED  every race, refreshed every 120 s;
      CONTACT  only races this AI has made contact with (one of their machines or buildings
               came within scanner range of one of ours, or within DEFEND_RADIUS of our pod),
               and only their army count (no strength, composition or defences).

    Read-only on the game; deterministic; transient (rebuilt after a load).
*/

#ifndef _MACHLOG_AIINTEL_HPP
#define _MACHLOG_AIINTEL_HPP

#include "base/base.hpp"
#include "ctl/vector.hpp"
#include "mathex/point2d.hpp"
#include "phys/phys.hpp"
#include "machphys/machphys.hpp"
#include "machlog/machlog.hpp"
#include "machlog/aimatch.hpp"
#include "machlog/aidifdat.hpp"

class MachActor;

class MachLogAIIntel
{
public:
	struct KindStrength
	{
		MachLogAIKind	kind_;
		double			strength_;
	};
	typedef ctl_vector< KindStrength > Composition;

	struct RaceIntel
	{
		bool		hostile_;		// in game and not allied
		bool		known_;			// this AI has a picture of it at all
		bool		alive_;			// has a pod, a fighting machine or a building
		bool		countsOnly_;	// CONTACT: only armyCount_ is known
		int			armyCount_;
		double		armyStrength_;
		double		defenceStrength_;	// turrets within the defence radius of its base
		int			mines_;
		int			carriers_;
		bool		hasBase_;
		MexPoint2d	base_;			// its pod (else any building, else any machine)
		double		distance_;		// from our pod to its base (0 if either is unknown)
		Composition	composition_;	// army + defences by kind (empty if countsOnly_)
		// At home: fighting machines within the defence radius of its base (not countsOnly_).
		int			homeCount_;
		double		homeStrength_;
		Composition	homeComposition_;	// home army + defences by kind (empty if countsOnly_)
		PhysAbsoluteTime asOf_;
	};

	MachLogAIIntel();

	// Refresh as the tier's intel mode allows. defenceRadius: turrets this near a base defend it.
	void update( MachPhys::Race myRace, MachLogAIDifficultyData::IntelMode, double defenceRadius, double defendRadius );

	const RaceIntel& race( MachPhys::Race ) const;

	// The fighting machines (aggressors, administrators) of a race and their strength.
	static bool isFightingMachine( const MachActor& );
	static bool isHostile( MachPhys::Race myRace, MachPhys::Race other );
	// The base position of a race, as described above.
	static bool basePosition( MachPhys::Race, MexPoint2d* );

	static void add( Composition*, const MachActor& );
	// Strength-weighted mean of MachLogAIMatchups::advantage over every pair; 1 if either is empty.
	static double advantage( const Composition& ours, const Composition& theirs );
	static double total( const Composition& );

private:
	void read( MachPhys::Race myRace, MachPhys::Race r, double defenceRadius, bool countsOnly, RaceIntel* );
	bool inContact( MachPhys::Race myRace, MachPhys::Race r, double defendRadius ) const;

	RaceIntel			races_[ MachPhys::N_RACES ];
	bool				contacted_[ MachPhys::N_RACES ];
	PhysAbsoluteTime	nextRefresh_;
};

#endif

/* End AIINTEL.HPP **************************************************/

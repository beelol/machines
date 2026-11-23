/*
 * A I M A T C H . H P P
 * (c) Charybdis Limited, 1998. All Rights Reserved
 */

/*
    MachLogAIMatchups

    How well one kind of armed thing fares against another, worked out from the game's own
    data (data/parmdata.dat through MachPhysData): hit points, armour, speed, accuracy and the
    damage, range, burst and reload time of each weapon of its weapon combo. Nothing in here is
    hand-tuned per unit.

    score( attacker, target ) is the 1-on-1 exchange ratio: the time the target needs to kill
    the attacker divided by the time the attacker needs to kill the target, with the game's
    armour rule (armour soaks all but 1 point of a hit until it is used up) and the range gap
    (the shorter-ranged side must close the gap at its speed under fire; a static target that
    is outranged can never shoot back). 1 = even; clamped to [minScore, maxScore].

    advantage( attacker, target ) turns that into a per-cost force multiplier (Lanchester's
    square law: an equal budget of attackers is worth sqrt(score) x cost(target)/cost(attacker)
    targets), so strengths measured in cost can be compared directly.

    Used only by tiered skirmish AIs (MachLogAIBrain and the hooks it drives); a preference,
    never a rule. Deterministic, no random numbers; the cache is transient (never saved).
*/

#ifndef _MACHLOG_AIMATCH_HPP
#define _MACHLOG_AIMATCH_HPP

#include <map>

#include "base/base.hpp"
#include "stdlib/string.hpp"
#include "machphys/machphys.hpp"
#include "machlog/machlog.hpp"

class MachActor;
class MachLogProductionUnit;

// A kind of thing: object type, sub type, hardware/software level and weapon combo
// (N_WEAPON_COMBOS when unarmed).
struct MachLogAIKind
{
	MachLog::ObjectType	type_;
	int					subType_;
	int					hwLevel_;
	int					swLevel_;
	int					combo_;

	bool operator <( const MachLogAIKind& ) const;
	bool operator ==( const MachLogAIKind& ) const;
};

class MachLogAIMatchups
{
public:
	static MachLogAIMatchups& instance();

	enum { MAX_WEAPONS = 3 };

	struct WeaponStats
	{
		double	damage_;		// per round
		double	range_;
		double	roundsPerSecond_;	// mean rounds per burst / reload time
	};

	// The data behind a kind.
	struct Profile
	{
		bool		valid_;
		bool		static_;	// a construction
		double		hp_;
		double		armour_;
		double		cost_;
		double		speed_;		// metres per second (0 for a construction)
		double		accuracy_;	// 0..1
		double		maxRange_;	// longest damaging weapon (0 if none)
		bool		glider_;	// flies (GLIDER locomotion)
		int			sentryLevel_;	// SENTRY emplacement level (3 = ground only, 4 = air only), else 0
		int			nWeapons_;
		WeaponStats	weapons_[ MAX_WEAPONS ];
	};

	// The kind of a live actor (machine or construction). False for anything else.
	static bool kindOf( const MachActor&, MachLogAIKind* );
	// The kind a factory would build for this request (first legal combo if none is given).
	static bool kindOf( const MachLogProductionUnit&, MachLogAIKind* );

	// Learnt from a live actor the first time a kind is seen, or read from MachPhysData.
	const Profile& profile( const MachLogAIKind& );
	const Profile& profile( const MachActor& );

	// Exchange ratio, cached. Unarmed attacker: minScore; unarmed target: maxScore.
	double score( const MachLogAIKind& attacker, const MachLogAIKind& target );
	// Per-cost force multiplier: sqrt( score ) x cost(target) / cost(attacker).
	double advantage( const MachLogAIKind& attacker, const MachLogAIKind& target );

	// Seconds for this attacker's weapons to destroy that target at full health, ignoring range.
	static double timeToKill( const Profile& attacker, const Profile& target );
	// MachLogCanAttack::canFireAt's rules for kinds: sentries hit only ground (level 3) or only
	// flying (level 4) machines; weapons of 20m or less cannot reach a flying machine.
	static bool canFireAt( const Profile& shooter, const Profile& target );

	// "KNIGHT L3 LR_PULSE_CANNON_X2", for logs.
	static string kindName( const MachLogAIKind& );

	static double minScore();
	static double maxScore();

private:
	MachLogAIMatchups();
	~MachLogAIMatchups();
	MachLogAIMatchups( const MachLogAIMatchups& );
	MachLogAIMatchups& operator =( const MachLogAIMatchups& );

	static void addWeapons( MachPhys::WeaponCombo, Profile* );
	static bool profileFromData( const MachLogAIKind&, Profile* );

	typedef std::map< MachLogAIKind, Profile >	Profiles;
	typedef std::pair< MachLogAIKind, MachLogAIKind > KindPair;
	typedef std::map< KindPair, double >		Scores;

	Profiles	profiles_;
	Scores		scores_;
	Profile		invalid_;
};

#endif

/* End AIMATCH.HPP **************************************************/

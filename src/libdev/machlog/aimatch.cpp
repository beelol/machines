/*
 * A I M A T C H . C P P
 * (c) Charybdis Limited, 1998. All Rights Reserved
 */

#include "machlog/aimatch.hpp"

#include <cmath>
#include <cstdio>
#include <sstream>

#include "machphys/armourer.hpp"
#include "machphys/mphydata.hpp"
#include "machphys/objdata.hpp"
#include "machphys/machdata.hpp"
#include "machphys/aggrdata.hpp"
#include "machphys/admndata.hpp"
#include "machphys/msemdata.hpp"
#include "machphys/wepdata.hpp"
#include "machphys/levels.hpp"
#include "machphys/legcombo.hpp"

#include "machlog/actor.hpp"
#include "machlog/administ.hpp"
#include "machlog/aggressr.hpp"
#include "machlog/canattac.hpp"
#include "machlog/constron.hpp"
#include "machlog/machine.hpp"
#include "machlog/missilem.hpp"
#include "machlog/produnit.hpp"

// Bounds on the exchange ratio: an unarmed side, or a static target that can never shoot
// back, is "as good as it gets" rather than infinite, so averages stay finite.
static const double scoreFloor = 0.05;
static const double scoreCeiling = 20.0;
static const double infiniteTime = 1.0e9;

bool MachLogAIKind::operator <( const MachLogAIKind& rhs ) const
{
	if( type_ != rhs.type_ ) return type_ < rhs.type_;
	if( subType_ != rhs.subType_ ) return subType_ < rhs.subType_;
	if( hwLevel_ != rhs.hwLevel_ ) return hwLevel_ < rhs.hwLevel_;
	if( swLevel_ != rhs.swLevel_ ) return swLevel_ < rhs.swLevel_;
	return combo_ < rhs.combo_;
}

bool MachLogAIKind::operator ==( const MachLogAIKind& rhs ) const
{
	return type_ == rhs.type_ and subType_ == rhs.subType_ and hwLevel_ == rhs.hwLevel_
		and swLevel_ == rhs.swLevel_ and combo_ == rhs.combo_;
}

//static
MachLogAIMatchups& MachLogAIMatchups::instance()
{
	static MachLogAIMatchups instance_;
	return instance_;
}

MachLogAIMatchups::MachLogAIMatchups()
{
	invalid_.valid_ = false;
	invalid_.static_ = false;
	invalid_.hp_ = invalid_.armour_ = invalid_.cost_ = invalid_.speed_ = invalid_.accuracy_ = invalid_.maxRange_ = 0.0;
	invalid_.nWeapons_ = 0;
	invalid_.glider_ = false;
	invalid_.sentryLevel_ = 0;
}

MachLogAIMatchups::~MachLogAIMatchups()
{
}

//static
double MachLogAIMatchups::minScore()
{
	return scoreFloor;
}

//static
double MachLogAIMatchups::maxScore()
{
	return scoreCeiling;
}

// Weapons that do no conventional damage in a fight: the administrators' healing
// superchargers, the orb of treachery (converts), and the strategic ion cannon and nuke,
// which have their own launch logic and reload in minutes.
static bool damagingWeapon( MachPhys::WeaponType type )
{
	switch( type )
	{
		case MachPhys::SUPERCHARGE_ADVANCED:
		case MachPhys::SUPERCHARGE_SUPER:
		case MachPhys::ORB_OF_TREACHERY:
		case MachPhys::ION_ORBITAL_CANNON:
		case MachPhys::NUCLEAR_MISSILE:
			return false;
		default:
			return true;
	}
}

//static
void MachLogAIMatchups::addWeapons( MachPhys::WeaponCombo combo, Profile* pP )
{
	pP->nWeapons_ = 0;
	pP->maxRange_ = 0.0;
	if( combo >= MachPhys::N_WEAPON_COMBOS )
		return;
	MachPhys::WeaponType types[ MachPhys::N_MOUNTINGS ];
	MachPhys::Mounting mountings[ MachPhys::N_MOUNTINGS ];
	const int n = MachPhysArmourer::comboWeapons( combo, types, mountings );
	for( int i = 0; i < n and pP->nWeapons_ < MAX_WEAPONS; ++i )
	{
		if( not damagingWeapon( types[ i ] ) )
			continue;
		const MachPhysWeaponData& w = MachPhysData::instance().weaponData( types[ i ] );
		if( w.damagePoints() <= 0 or w.reloadTime() <= 0.0 )
			continue;
		// A burst is all its rounds when fixed, else 1..n with equal chance (MachLogWeapon::fire).
		const double n = w.nRoundsPerBurst();
		const double rounds = w.fixedBurst() ? n : ( n + 1.0 ) / 2.0;
		WeaponStats& s = pP->weapons_[ pP->nWeapons_++ ];
		s.damage_ = w.damagePoints();
		s.range_ = w.range();
		s.roundsPerSecond_ = rounds / w.reloadTime();
		if( s.range_ > pP->maxRange_ )
			pP->maxRange_ = s.range_;
	}
}

//static
bool MachLogAIMatchups::kindOf( const MachActor& actor, MachLogAIKind* pKind )
{
	PRE( pKind != NULL );
	if( actor.objectIsMachine() )
	{
		const MachLogMachine& machine = actor.asMachine();
		pKind->hwLevel_ = machine.hwLevel();
		pKind->swLevel_ = machine.swLevel();
	}
	else if( actor.objectIsConstruction() )
	{
		pKind->hwLevel_ = actor.asConstruction().level();
		pKind->swLevel_ = 0;
	}
	else
		return false;
	pKind->type_ = actor.objectType();
	pKind->subType_ = actor.subType();
	pKind->combo_ = actor.objectIsCanAttack() ? actor.asCanAttack().weaponCombo() : MachPhys::N_WEAPON_COMBOS;
	return true;
}

static MachPhys::WeaponCombo firstLegalCombo( MachLog::ObjectType type, int subType, int hwLevel )
{
	const MachPhysLevels& levels = MachPhysLevels::instance();
	MachPhysLegalWeaponCombos::LegalWeaponCombos combos;
	if( type == MachLog::AGGRESSOR )
	{
		if( not levels.levelValid( _STATIC_CAST( MachPhys::AggressorSubType, subType ), hwLevel ) )
			return MachPhys::N_WEAPON_COMBOS;
		combos = MachPhysLegalWeaponCombos::instance().legalWeaponCombos( _STATIC_CAST( MachPhys::AggressorSubType, subType ), hwLevel );
	}
	else if( type == MachLog::ADMINISTRATOR )
	{
		if( not levels.levelValid( _STATIC_CAST( MachPhys::AdministratorSubType, subType ), hwLevel ) )
			return MachPhys::N_WEAPON_COMBOS;
		combos = MachPhysLegalWeaponCombos::instance().legalWeaponCombos( _STATIC_CAST( MachPhys::AdministratorSubType, subType ), hwLevel );
	}
	return combos.empty() ? MachPhys::N_WEAPON_COMBOS : combos.front();
}

//static
bool MachLogAIMatchups::kindOf( const MachLogProductionUnit& prod, MachLogAIKind* pKind )
{
	PRE( pKind != NULL );
	if( prod.type() != MachLog::AGGRESSOR and prod.type() != MachLog::ADMINISTRATOR )
		return false;
	pKind->type_ = prod.type();
	pKind->subType_ = prod.subType();
	pKind->hwLevel_ = prod.hwLevel();
	pKind->swLevel_ = prod.swLevel();
	pKind->combo_ = prod.weaponCombo();
	if( pKind->combo_ >= MachPhys::N_WEAPON_COMBOS )
		pKind->combo_ = firstLegalCombo( prod.type(), prod.subType(), prod.hwLevel() );
	return pKind->combo_ < MachPhys::N_WEAPON_COMBOS;
}

//static
bool MachLogAIMatchups::profileFromData( const MachLogAIKind& kind, Profile* pP )
{
	const MachPhysLevels& levels = MachPhysLevels::instance();
	const MachPhysMachineData* pData = NULL;
	double accuracy = 100.0;
	if( kind.type_ == MachLog::AGGRESSOR )
	{
		const MachPhys::AggressorSubType sub = _STATIC_CAST( MachPhys::AggressorSubType, kind.subType_ );
		if( not levels.levelValid( sub, kind.hwLevel_, kind.swLevel_ ) )
			return false;
		const MachPhysAggressorData& data = MachPhysData::instance().aggressorData( sub, kind.hwLevel_, kind.swLevel_ );
		pData = &data;
		accuracy = data.accuracy();
	}
	else if( kind.type_ == MachLog::ADMINISTRATOR )
	{
		const MachPhys::AdministratorSubType sub = _STATIC_CAST( MachPhys::AdministratorSubType, kind.subType_ );
		if( not levels.levelValid( sub, kind.hwLevel_, kind.swLevel_ ) )
			return false;
		const MachPhysAdministratorData& data = MachPhysData::instance().administratorData( sub, kind.hwLevel_, kind.swLevel_ );
		pData = &data;
		accuracy = data.accuracy();
	}
	else
		return false;

	pP->valid_ = true;
	pP->static_ = false;
	pP->hp_ = pData->hitPoints();
	pP->armour_ = pData->armour();
	pP->cost_ = pData->cost();
	pP->speed_ = pData->speed();
	pP->accuracy_ = accuracy / 100.0;
	pP->glider_ = pData->locomotionType() == MachPhys::GLIDER;
	pP->sentryLevel_ = 0;
	addWeapons( _STATIC_CAST( MachPhys::WeaponCombo, kind.combo_ ), pP );
	return true;
}

const MachLogAIMatchups::Profile& MachLogAIMatchups::profile( const MachLogAIKind& kind )
{
	Profiles::iterator i = profiles_.find( kind );
	if( i != profiles_.end() )
		return i->second;
	Profile p;
	if( not profileFromData( kind, &p ) )
		return invalid_;
	return profiles_.insert( Profiles::value_type( kind, p ) ).first->second;
}

const MachLogAIMatchups::Profile& MachLogAIMatchups::profile( const MachActor& actor )
{
	MachLogAIKind kind;
	if( not kindOf( actor, &kind ) )
		return invalid_;
	Profiles::iterator i = profiles_.find( kind );
	if( i != profiles_.end() )
		return i->second;

	// Learn the kind from the actor's own (static) data.
	Profile p;
	if( not profileFromData( kind, &p ) )
	{
		const MachPhysObjectData& data = actor.objectData();
		p.valid_ = true;
		p.static_ = actor.objectIsConstruction();
		p.hp_ = data.hitPoints();
		p.armour_ = data.armour();
		p.cost_ = data.cost();
		p.speed_ = actor.objectIsMachine() ? actor.asMachine().machineData().speed() : 0.0;
		p.glider_ = actor.objectIsMachine() and actor.asMachine().machineData().locomotionType() == MachPhys::GLIDER;
		p.sentryLevel_ = ( kind.type_ == MachLog::MISSILE_EMPLACEMENT and kind.subType_ == MachPhys::SENTRY ) ? kind.hwLevel_ : 0;
		double accuracy = 100.0;
		if( actor.objectType() == MachLog::MISSILE_EMPLACEMENT )
			accuracy = actor.asMissileEmplacement().data().accuracy();
		p.accuracy_ = accuracy / 100.0;
		addWeapons( _STATIC_CAST( MachPhys::WeaponCombo, kind.combo_ ), &p );
	}
	return profiles_.insert( Profiles::value_type( kind, p ) ).first->second;
}

//static
double MachLogAIMatchups::timeToKill( const Profile& a, const Profile& t )
{
	// The game's armour rule (MachActor::updateArmourAndHps): a hit of d points takes d-1 off
	// the armour and 1 off the hit points while armour lasts, then d off the hit points.
	double drain = 0.0;		// armour lost per second
	double leak = 0.0;		// hit points lost per second while armour lasts
	double full = 0.0;		// hit points lost per second once it is gone
	for( int i = 0; i < a.nWeapons_; ++i )
	{
		const WeaponStats& w = a.weapons_[ i ];
		const double hits = w.roundsPerSecond_ * a.accuracy_;
		drain += hits * ( w.damage_ > 1.0 ? w.damage_ - 1.0 : 0.0 );
		leak += hits * ( w.damage_ < 1.0 ? w.damage_ : 1.0 );
		full += hits * w.damage_;
	}
	if( full <= 0.0 )
		return infiniteTime;
	if( drain <= 0.0 or t.armour_ <= 0.0 )
		return t.armour_ <= 0.0 ? t.hp_ / full : ( leak > 0.0 ? t.hp_ / leak : infiniteTime );
	const double armourTime = t.armour_ / drain;
	const double hpLost = leak * armourTime;
	if( hpLost >= t.hp_ )
		return t.hp_ / leak;
	return armourTime + ( t.hp_ - hpLost ) / full;
}

//static
bool MachLogAIMatchups::canFireAt( const Profile& shooter, const Profile& target )
{
	if( shooter.sentryLevel_ != 0 )
		return ( shooter.sentryLevel_ == 4 ) == target.glider_;
	if( target.glider_ and shooter.maxRange_ <= 20.0 )
		return false;
	return shooter.nWeapons_ > 0;
}

double MachLogAIMatchups::score( const MachLogAIKind& attacker, const MachLogAIKind& target )
{
	const KindPair key( attacker, target );
	Scores::iterator i = scores_.find( key );
	if( i != scores_.end() )
		return i->second;

	const Profile& a = profile( attacker );
	const Profile& t = profile( target );
	double result = 1.0;
	if( a.valid_ and t.valid_ )
	{
		double tA = canFireAt( a, t ) ? timeToKill( a, t ) : infiniteTime;	// attacker kills target
		double tT = canFireAt( t, a ) ? timeToKill( t, a ) : infiniteTime;	// target kills attacker
		const double gap = a.maxRange_ - t.maxRange_;
		if( gap > 0.0 and tT < infiniteTime )
		{
			// The target must close the gap under fire; a static one never can.
			tT = ( t.static_ or t.speed_ <= 0.0 ) ? infiniteTime : tT + gap / t.speed_;
		}
		else if( gap < 0.0 and tA < infiniteTime )
			tA = a.speed_ <= 0.0 ? infiniteTime : tA - gap / a.speed_;

		if( tA >= infiniteTime )
			result = scoreFloor;
		else if( tT >= infiniteTime )
			result = scoreCeiling;
		else
			result = tT / tA;
		if( result < scoreFloor ) result = scoreFloor;
		if( result > scoreCeiling ) result = scoreCeiling;
	}
	scores_.insert( Scores::value_type( key, result ) );
	return result;
}

double MachLogAIMatchups::advantage( const MachLogAIKind& attacker, const MachLogAIKind& target )
{
	const Profile& a = profile( attacker );
	const Profile& t = profile( target );
	if( not a.valid_ or not t.valid_ or a.cost_ <= 0.0 or t.cost_ <= 0.0 )
		return 1.0;
	return std::sqrt( score( attacker, target ) ) * t.cost_ / a.cost_;
}

static const char* typeName( MachLog::ObjectType type, int subType )
{
	switch( type )
	{
		case MachLog::AGGRESSOR:
			switch( subType )
			{
				case MachPhys::GRUNT:    return "GRUNT";
				case MachPhys::ASSASSIN: return "ASSASSIN";
				case MachPhys::KNIGHT:   return "KNIGHT";
				case MachPhys::BALLISTA: return "BALLISTA";
				default:                 return "NINJA";
			}
		case MachLog::ADMINISTRATOR:
			switch( subType )
			{
				case MachPhys::BOSS:     return "BOSS";
				case MachPhys::OVERSEER: return "OVERSEER";
				default:                 return "COMMANDER";
			}
		case MachLog::MISSILE_EMPLACEMENT:
			switch( subType )
			{
				case MachPhys::TURRET:   return "TURRET";
				case MachPhys::SENTRY:   return "SENTRY";
				case MachPhys::LAUNCHER: return "LAUNCHER";
				default:                 return "ICBM";
			}
		case MachLog::POD:              return "POD";
		case MachLog::FACTORY:          return "FACTORY";
		case MachLog::GARRISON:         return "GARRISON";
		case MachLog::MINE:             return "MINE";
		case MachLog::SMELTER:          return "SMELTER";
		case MachLog::BEACON:           return "BEACON";
		case MachLog::HARDWARE_LAB:     return "HARDWARE_LAB";
		case MachLog::CONSTRUCTOR:      return "CONSTRUCTOR";
		case MachLog::RESOURCE_CARRIER: return "RESOURCE_CARRIER";
		case MachLog::GEO_LOCATOR:      return "GEO_LOCATOR";
		case MachLog::SPY_LOCATOR:      return "SPY_LOCATOR";
		case MachLog::TECHNICIAN:       return "TECHNICIAN";
		case MachLog::APC:              return "APC";
		default:                        return "OBJECT";
	}
}

//static
string MachLogAIMatchups::kindName( const MachLogAIKind& kind )
{
	std::ostringstream o;
	o << typeName( kind.type_, kind.subType_ ) << " L" << kind.hwLevel_;
	if( kind.combo_ < MachPhys::N_WEAPON_COMBOS )
		o << " " << _STATIC_CAST( MachPhys::WeaponCombo, kind.combo_ );
	return o.str().c_str();
}

/* End AIMATCH.CPP **************************************************/

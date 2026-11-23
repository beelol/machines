/*
 * A I I N T E L . C P P
 * (c) Charybdis Limited, 1998. All Rights Reserved
 */

#include "machlog/aiintel.hpp"

#include "ctl/list.hpp"
#include "ctl/pvector.hpp"

#include "sim/manager.hpp"

#include "machphys/machdata.hpp"

#include "machlog/actor.hpp"
#include "machlog/administ.hpp"
#include "machlog/aggressr.hpp"
#include "machlog/machine.hpp"
#include "machlog/missilem.hpp"
#include "machlog/mine.hpp"
#include "machlog/pod.hpp"
#include "machlog/races.hpp"
#include "machlog/rescarr.hpp"

// INTEL_MODE DELAYED re-reads everything this often.
static const PhysRelativeTime delayedRefresh = 120.0;

MachLogAIIntel::MachLogAIIntel()
:	nextRefresh_( 0.0 )
{
	for( int r = 0; r != MachPhys::N_RACES; ++r )
	{
		RaceIntel& i = races_[ r ];
		i.hostile_ = i.known_ = i.alive_ = i.countsOnly_ = i.hasBase_ = false;
		i.armyCount_ = i.mines_ = i.carriers_ = i.homeCount_ = 0;
		i.armyStrength_ = i.defenceStrength_ = i.distance_ = i.homeStrength_ = 0.0;
		i.asOf_ = 0.0;
		contacted_[ r ] = false;
	}
}

//static
bool MachLogAIIntel::isFightingMachine( const MachActor& actor )
{
	return actor.objectType() == MachLog::AGGRESSOR or actor.objectType() == MachLog::ADMINISTRATOR;
}

//static
bool MachLogAIIntel::isHostile( MachPhys::Race myRace, MachPhys::Race other )
{
	const MachLogRaces& races = MachLogRaces::instance();
	return other != myRace and races.raceInGame( other )
		and races.dispositionToRace( myRace, other ) != MachLogRaces::ALLY;
}

//static
bool MachLogAIIntel::basePosition( MachPhys::Race r, MexPoint2d* pPosition )
{
	const MachLogRaces& races = MachLogRaces::instance();
	if( races.pods( r ).size() > 0 )
	{
		*pPosition = races.pods( r ).front()->position();
		return true;
	}
	const MachLogRaces::Objects& objects = races.raceObjects( r );
	for( MachLogRaces::Objects::const_iterator i = objects.begin(); i != objects.end(); ++i )
		if( (*i)->objectIsConstruction() and not (*i)->isDead() )
		{
			*pPosition = (*i)->position();
			return true;
		}
	for( MachLogRaces::Objects::const_iterator i = objects.begin(); i != objects.end(); ++i )
		if( (*i)->objectIsMachine() and not (*i)->isDead() )
		{
			*pPosition = (*i)->position();
			return true;
		}
	return false;
}

//static
void MachLogAIIntel::add( Composition* pComposition, const MachActor& actor )
{
	MachLogAIKind kind;
	const double strength = actor.militaryStrength();
	if( strength <= 0.0 or not MachLogAIMatchups::kindOf( actor, &kind ) )
		return;
	for( Composition::iterator i = pComposition->begin(); i != pComposition->end(); ++i )
		if( i->kind_ == kind )
		{
			i->strength_ += strength;
			return;
		}
	KindStrength ks;
	ks.kind_ = kind;
	ks.strength_ = strength;
	pComposition->push_back( ks );
}

//static
double MachLogAIIntel::total( const Composition& composition )
{
	double sum = 0.0;
	for( Composition::const_iterator i = composition.begin(); i != composition.end(); ++i )
		sum += i->strength_;
	return sum;
}

//static
double MachLogAIIntel::advantage( const Composition& ours, const Composition& theirs )
{
	const double ourTotal = total( ours );
	const double theirTotal = total( theirs );
	if( ourTotal <= 0.0 or theirTotal <= 0.0 )
		return 1.0;
	MachLogAIMatchups& matchups = MachLogAIMatchups::instance();
	double sum = 0.0;
	for( Composition::const_iterator a = ours.begin(); a != ours.end(); ++a )
		for( Composition::const_iterator t = theirs.begin(); t != theirs.end(); ++t )
			sum += a->strength_ * t->strength_ * matchups.advantage( a->kind_, t->kind_ );
	return sum / ( ourTotal * theirTotal );
}

const MachLogAIIntel::RaceIntel& MachLogAIIntel::race( MachPhys::Race r ) const
{
	PRE( r < MachPhys::N_RACES );
	return races_[ r ];
}

bool MachLogAIIntel::inContact( MachPhys::Race myRace, MachPhys::Race r, double defendRadius ) const
{
	const MachLogRaces& races = MachLogRaces::instance();
	const MachLogRaces::Objects& theirs = races.raceObjects( r );
	const MachLogRaces::Objects& ours = races.raceObjects( myRace );
	const bool havePod = races.pods( myRace ).size() > 0;
	const MexPoint2d pod = havePod ? MexPoint2d( races.pods( myRace ).front()->position() ) : MexPoint2d( 0, 0 );
	const MATHEX_SCALAR sqrDefend = defendRadius * defendRadius;

	for( MachLogRaces::Objects::const_iterator t = theirs.begin(); t != theirs.end(); ++t )
	{
		const MachActor& them = **t;
		if( them.isDead() or not ( them.objectIsMachine() or them.objectIsConstruction() ) )
			continue;
		const MexPoint2d where( them.position() );
		if( havePod and where.sqrEuclidianDistance( pod ) <= sqrDefend )
			return true;
		for( MachLogRaces::Objects::const_iterator o = ours.begin(); o != ours.end(); ++o )
		{
			if( not (*o)->objectIsMachine() or (*o)->isDead() )
				continue;
			const MATHEX_SCALAR range = (*o)->asMachine().machineData().scannerRange();
			if( where.sqrEuclidianDistance( MexPoint2d( (*o)->position() ) ) <= range * range )
				return true;
		}
	}
	return false;
}

void MachLogAIIntel::read( MachPhys::Race myRace, MachPhys::Race r, double defenceRadius, bool countsOnly, RaceIntel* pI )
{
	const MachLogRaces& races = MachLogRaces::instance();
	pI->known_ = true;
	pI->countsOnly_ = countsOnly;
	pI->asOf_ = SimManager::instance().currentTime();
	pI->composition_.erase( pI->composition_.begin(), pI->composition_.end() );
	pI->homeComposition_.erase( pI->homeComposition_.begin(), pI->homeComposition_.end() );
	pI->armyCount_ = 0;
	pI->armyStrength_ = 0.0;
	pI->defenceStrength_ = 0.0;
	pI->homeCount_ = 0;
	pI->homeStrength_ = 0.0;

	for( MachLogRaces::Aggressors::const_iterator i = races.aggressors( r ).begin(); i != races.aggressors( r ).end(); ++i )
		if( not (*i)->isDead() )
		{
			++pI->armyCount_;
			pI->armyStrength_ += (*i)->militaryStrength();
			if( not countsOnly )
				add( &pI->composition_, **i );
		}
	for( MachLogRaces::Administrators::const_iterator i = races.administrators( r ).begin(); i != races.administrators( r ).end(); ++i )
		if( not (*i)->isDead() )
		{
			++pI->armyCount_;
			pI->armyStrength_ += (*i)->militaryStrength();
			if( not countsOnly )
				add( &pI->composition_, **i );
		}

	pI->hasBase_ = basePosition( r, &pI->base_ );
	MexPoint2d ourBase;
	pI->distance_ = ( pI->hasBase_ and basePosition( myRace, &ourBase ) ) ? ourBase.euclidianDistance( pI->base_ ) : 0.0;
	pI->alive_ = races.pods( r ).size() > 0 or pI->armyCount_ > 0 or races.nConstructions( r ) > 0;

	if( countsOnly )
	{
		// Only the head count is known: no strength, defences, economy or composition.
		pI->armyStrength_ = 0.0;
		pI->mines_ = pI->carriers_ = 0;
		return;
	}

	const MATHEX_SCALAR sqrRadius = defenceRadius * defenceRadius;

	// The army at home: fighting machines within the defence radius of the base, as of this read.
	if( pI->hasBase_ )
	{
		for( MachLogRaces::Aggressors::const_iterator i = races.aggressors( r ).begin(); i != races.aggressors( r ).end(); ++i )
			if( not (*i)->isDead() and MexPoint2d( (*i)->position() ).sqrEuclidianDistance( pI->base_ ) <= sqrRadius )
			{
				++pI->homeCount_;
				pI->homeStrength_ += (*i)->militaryStrength();
				add( &pI->homeComposition_, **i );
			}
		for( MachLogRaces::Administrators::const_iterator i = races.administrators( r ).begin(); i != races.administrators( r ).end(); ++i )
			if( not (*i)->isDead() and MexPoint2d( (*i)->position() ).sqrEuclidianDistance( pI->base_ ) <= sqrRadius )
			{
				++pI->homeCount_;
				pI->homeStrength_ += (*i)->militaryStrength();
				add( &pI->homeComposition_, **i );
			}
	}

	for( MachLogRaces::MissileEmplacements::const_iterator i = races.missileEmplacements( r ).begin(); i != races.missileEmplacements( r ).end(); ++i )
	{
		const MachLogMissileEmplacement& turret = **i;
		if( turret.isDead() or not pI->hasBase_ or MexPoint2d( turret.position() ).sqrEuclidianDistance( pI->base_ ) > sqrRadius )
			continue;
		const int strength = turret.militaryStrength();
		if( strength <= 0 )
			continue;
		pI->defenceStrength_ += strength;
		add( &pI->composition_, turret );
		add( &pI->homeComposition_, turret );
	}
	pI->mines_ = races.mines( r ).size();
	pI->carriers_ = races.resourceCarriers( r ).size();
}

void MachLogAIIntel::update( MachPhys::Race myRace, MachLogAIDifficultyData::IntelMode mode, double defenceRadius, double defendRadius )
{
	const PhysAbsoluteTime timeNow = SimManager::instance().currentTime();
	const bool refreshAll = mode == MachLogAIDifficultyData::INTEL_FULL
		or ( mode == MachLogAIDifficultyData::INTEL_DELAYED and timeNow >= nextRefresh_ );
	if( refreshAll and mode == MachLogAIDifficultyData::INTEL_DELAYED )
		nextRefresh_ = timeNow + delayedRefresh;

	for( MachPhys::Race r = MachPhys::RED; r < MachPhys::N_RACES; r = static_cast< MachPhys::Race >( r + 1 ) )
	{
		RaceIntel& i = races_[ r ];
		i.hostile_ = isHostile( myRace, r );
		if( not i.hostile_ )
		{
			i.known_ = false;
			continue;
		}
		if( mode == MachLogAIDifficultyData::INTEL_CONTACT )
		{
			if( not contacted_[ r ] )
				contacted_[ r ] = inContact( myRace, r, defendRadius );
			if( contacted_[ r ] )
				read( myRace, r, defenceRadius, true, &i );
		}
		else if( refreshAll )
			read( myRace, r, defenceRadius, false, &i );
	}
}

/* End AIINTEL.CPP **************************************************/

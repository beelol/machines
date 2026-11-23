/*
 * A I B R A I N . C P P
 * (c) Charybdis Limited, 1998. All Rights Reserved
 */

#include "machlog/aibrain.hpp"

#include <cstdio>
#include <cstdarg>
#include <cmath>
#include <algorithm>

#include "ctl/list.hpp"
#include "ctl/pvector.hpp"

#include "mathex/point2d.hpp"
#include "mathex/point3d.hpp"

#include "sim/manager.hpp"

#include "machlog/aitelem.hpp"
#include "machlog/administ.hpp"
#include "machlog/aggressr.hpp"
#include "machlog/constron.hpp"
#include "machlog/factory.hpp"
#include "machlog/mine.hpp"
#include "machlog/rescarr.hpp"
#include "machlog/smelter.hpp"
#include "machlog/construc.hpp"
#include "machlog/minesite.hpp"
#include "machlog/planet.hpp"
#include "machlog/pod.hpp"
#include "machlog/produnit.hpp"
#include "machlog/races.hpp"
#include "machlog/score.hpp"
#include "machlog/squad.hpp"
#include "machlog/strategy.hpp"
#include "machlog/optskatt.hpp"
#include "machlog/beacon.hpp"
#include "machlog/garrison.hpp"
#include "machlog/hwlab.hpp"
#include "machlog/missilem.hpp"
#include "machlog/aimatch.hpp"
#include "machlog/canattac.hpp"
#include "machlog/machine.hpp"

#include "machphys/mphydata.hpp"
#include "machphys/beacdata.hpp"
#include "machphys/harddata.hpp"
#include "machphys/minedata.hpp"
#include "machphys/poddata.hpp"
#include "machphys/smeldata.hpp"
#include "machphys/msemdata.hpp"
#include "machphys/garrdata.hpp"
#include "machphys/factdata.hpp"
#include "machphys/consdata.hpp"
#include "machphys/levels.hpp"
#include "machphys/legcombo.hpp"

/* //////////////////////////////////////////////////////////////// */

// The state machine. Transitions are tried in this order and the first that holds fires;
// MIN_STATE_TIME applies to every one except those to DEFEND.
//static
const MachLogAIBrain::StateDef MachLogAIBrain::states_[ N_STATES ] =
{
	{ BOOTSTRAP, "BOOTSTRAP", "Bootstrap", "Get income running: mines and carriers first" },
	{ BUILD_UP,  "BUILD_UP",  "Build up",  "Build the base and mass the next wave at home" },
	{ ASSAULT,   "ASSAULT",   "Assault",   "Release the wave, then mass the next one while it fights" },
	{ DEFEND,    "DEFEND",    "Defend",    "Clear enemies from around the pod" },
	{ RECOVER,   "RECOVER",   "Recover",   "Economy collapsed: rebuild mines and carriers" }
};

//static
const MachLogAIBrain::TransitionDef MachLogAIBrain::transitions_[] =
{
	{ BOOTSTRAP, DEFEND,    "base under attack",          "threat >= DEFEND_THREAT",                                         &MachLogAIBrain::threatHigh },
	{ BOOTSTRAP, RECOVER,   "economy collapsed",          "bmu < RECOVER_BANK, income == 0 and (minesComplete == 0 or carriers == 0) for 60s", &MachLogAIBrain::economyCollapsed },
	{ BOOTSTRAP, BUILD_UP,  "income is up",               "minesComplete >= BOOTSTRAP_MINES and carriers >= BOOTSTRAP_CARRIERS", &MachLogAIBrain::incomeUp },
	{ BOOTSTRAP, BUILD_UP,  "gave up waiting for income", "BOOTSTRAP_TIMEOUT seconds in BOOTSTRAP",                          &MachLogAIBrain::bootstrapTimedOut },
	{ BUILD_UP,  DEFEND,    "base under attack",          "threat >= DEFEND_THREAT",                                         &MachLogAIBrain::threatHigh },
	{ BUILD_UP,  RECOVER,   "economy collapsed",          "bmu < RECOVER_BANK, income == 0 and (minesComplete == 0 or carriers == 0) for 60s", &MachLogAIBrain::economyCollapsed },
	{ BUILD_UP,  ASSAULT,   "wave is ready",              "ready >= waveTarget, game time >= FIRST_ASSAULT_NOT_BEFORE and readyStrength x advantage >= ATTACK_ADVANTAGE x target's strength at home (fighting machines within HOME_RADIUS of its base + DEFENCE_WEIGHT x turrets there; Easy: whole head count)", &MachLogAIBrain::waveReady },
	{ BUILD_UP,  ASSAULT,   "waited long enough",         "BUILD_UP_TIMEOUT seconds in BUILD_UP, ready >= WAVE_MIN, game time >= FIRST_ASSAULT_NOT_BEFORE and readyStrength x advantage >= ATTACK_ADVANTAGE x target's strength at home (fighting machines within HOME_RADIUS of its base + DEFENCE_WEIGHT x turrets there; Easy: whole head count)", &MachLogAIBrain::buildUpTimedOut },
	{ BUILD_UP,  ASSAULT,   "forced attack",              "ATTACK_TIMEOUT > 0 seconds without a wave out (since the last assault ended, or the match start), game time >= FIRST_ASSAULT_NOT_BEFORE and forcible >= WAVE_MIN; no advantage check. The wave takes every attack squad's machines at home, below its MINIMUM too, except squads below their MINIMUM that production is filling now and the home guard (FORCED_HOME_GUARD: best defenders first; the wave waits until WAVE_MIN go besides the guard's minimum)", &MachLogAIBrain::forcedAttack },
	{ ASSAULT,   DEFEND,    "base under heavy attack",    "threat >= 2 * DEFEND_THREAT",                                     &MachLogAIBrain::threatVeryHigh },
	{ ASSAULT,   BUILD_UP,  "wave is losing",             "outStrength x advantage < RETREAT_RATIO x enemy strength near the wave (recalls it)", &MachLogAIBrain::waveLosing },
	{ ASSAULT,   BUILD_UP,  "wave is spent",              "ASSAULT_WINDOW over, 90s in ASSAULT and armyOut <= launched * REGROUP_FRACTION", &MachLogAIBrain::waveSpent },
	{ ASSAULT,   BUILD_UP,  "next wave is ready",         "ASSAULT_WINDOW over and ready >= waveTarget",                     &MachLogAIBrain::nextWaveReady },
	{ ASSAULT,   BUILD_UP,  "assault has run its course", "ASSAULT_WINDOW over and ASSAULT_MAX_TIME seconds in ASSAULT",     &MachLogAIBrain::assaultTimedOut },
	{ DEFEND,    BOOTSTRAP, "threat cleared",             "threat == 0 for DEFEND_CLEAR_TIME, came from BOOTSTRAP",          &MachLogAIBrain::clearToBootstrap },
	{ DEFEND,    BUILD_UP,  "threat cleared",             "threat == 0 for DEFEND_CLEAR_TIME, came from BUILD_UP or RECOVER", &MachLogAIBrain::clearToBuildUp },
	{ DEFEND,    ASSAULT,   "threat cleared",             "threat == 0 for DEFEND_CLEAR_TIME, came from ASSAULT",            &MachLogAIBrain::clearToAssault },
	{ RECOVER,   DEFEND,    "base under attack",          "threat >= DEFEND_THREAT",                                         &MachLogAIBrain::threatHigh },
	{ RECOVER,   BOOTSTRAP, "income restored",            "minesComplete >= 1, carriers >= 1 and income > 0",                &MachLogAIBrain::incomeRestored }
};

// Seconds the economy-collapse condition must hold before RECOVER.
static const PhysRelativeTime collapseHoldTime = 60.0;
// At most one "gate holding squads" decision per this many seconds.
static const PhysRelativeTime gateReportInterval = 60.0;
// At most one "deferring a building" decision per this many seconds.
static const PhysRelativeTime deferReportInterval = 60.0;
// A wave is not judged spent until it has had this long to leave home and fight.
static const PhysRelativeTime spentNotBefore = 90.0;
// The economy is protected until this many constructors exist: the first ones count as economy.
static const size_t economyConstructors = 2;
// INTEL_MODE DELAYED re-reads the enemy army this often.
static const PhysRelativeTime delayedIntelInterval = 120.0;
// A hostile within this of a wave machine is "near the wave" and close enough to fight rather
// than to walk past: the engine's own cut-off for an aggressive machine's search
// (MachLogRaces::findTargetClosestTo, 150m).
static const MATHEX_SCALAR engageRadius = 150.0;
// Target choice weighs a race's value by 1 / (1 + distance / this).
static const MATHEX_SCALAR targetDistanceScale = 1000.0;
// A machine of a wave picks its own target within its weapon range plus this.
static const MATHEX_SCALAR preferredReach = 50.0;
// At most one "advantage" decision per this many seconds while it does not change.
static const PhysRelativeTime advantageReportInterval = 60.0;

/* //////////////////////////////////////////////////////////////// */

static string format( const char* pFormat, ... ) __attribute__(( format( printf, 1, 2 ) ));

static string format( const char* pFormat, ... )
{
	char buffer[ 512 ];
	va_list args;
	va_start( args, pFormat );
	vsnprintf( buffer, sizeof( buffer ), pFormat, args );
	va_end( args );
	return buffer;
}

static string clockText( PhysRelativeTime seconds )
{
	const int s = seconds > 0 ? _STATIC_CAST( int, seconds ) : 0;
	return format( "%d:%02d", s / 60, s % 60 );
}

// The squad's attack operation, or NULL if it has none (construct, locate, carriers...).
static const MachLogTaskAttackOperation* attackOperationOf( const MachLogSquadron& squad )
{
	if( squad.strategy().currentOperationType() != MachLogOperation::TASK_ATTACK_OPERATION )
		return NULL;
	return &_STATIC_CAST( const MachLogTaskAttackOperation&, squad.strategy().currentOperation() );
}

static const char* machineTypeName( MachLog::ObjectType type, int subType )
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
		case MachLog::ADMINISTRATOR:    return "ADMINISTRATOR";
		case MachLog::CONSTRUCTOR:      return "CONSTRUCTOR";
		case MachLog::RESOURCE_CARRIER: return "RESOURCE_CARRIER";
		case MachLog::GEO_LOCATOR:      return "GEO_LOCATOR";
		case MachLog::SPY_LOCATOR:      return "SPY_LOCATOR";
		case MachLog::TECHNICIAN:       return "TECHNICIAN";
		case MachLog::APC:              return "APC";
		default:                        return "MACHINE";
	}
}

static bool isHostile( MachPhys::Race myRace, MachPhys::Race other )
{
	const MachLogRaces& races = MachLogRaces::instance();
	return other != myRace and races.raceInGame( other )
		and races.dispositionToRace( myRace, other ) != MachLogRaces::ALLY;
}

static bool isFightingMachine( const MachLogMachine& machine )
{
	return machine.objectType() == MachLog::AGGRESSOR or machine.objectType() == MachLog::ADMINISTRATOR;
}

// What a construction of this kind costs to build, from the same data the game charges by.
static MachPhys::BuildingMaterialUnits constructionCost( const MachLogProductionUnit& unit )
{
	const MachPhysData& data = MachPhysData::instance();
	const size_t hwLevel = unit.hwLevel();
	switch( unit.type() )
	{
		case MachLog::BEACON:              return data.beaconData( hwLevel ).cost();
		case MachLog::FACTORY:             return data.factoryData( _STATIC_CAST( MachPhys::FactorySubType, unit.subType() ), hwLevel ).cost();
		case MachLog::GARRISON:            return data.garrisonData( hwLevel ).cost();
		case MachLog::HARDWARE_LAB:        return data.hardwareLabData( _STATIC_CAST( MachPhys::HardwareLabSubType, unit.subType() ), hwLevel ).cost();
		case MachLog::POD:                 return data.podData( hwLevel ).cost();
		case MachLog::MINE:                return data.mineData( hwLevel ).cost();
		case MachLog::MISSILE_EMPLACEMENT: return data.missileEmplacementData( _STATIC_CAST( MachPhys::MissileEmplacementSubType, unit.subType() ), hwLevel ).cost();
		case MachLog::SMELTER:             return data.smelterData( hwLevel ).cost();
		default:                           return 0;
	}
}

template< class CONSTRUCTIONS >
static void addUnpaidCost( const CONSTRUCTIONS& constructions, MachPhys::BuildingMaterialUnits* pTotal )
{
	for( typename CONSTRUCTIONS::const_iterator i = constructions.begin(); i != constructions.end(); ++i )
	{
		const MachLogConstruction& construction = **i;
		if( not construction.isComplete() )
			*pTotal += construction.objectData().cost() - construction.constructedUnits();
	}
}

// The money still to be paid on this race's constructions in progress.
static MachPhys::BuildingMaterialUnits unpaidConstructionCost( MachPhys::Race race )
{
	const MachLogRaces& races = MachLogRaces::instance();
	MachPhys::BuildingMaterialUnits total = 0;
	addUnpaidCost( races.beacons( race ), &total );
	addUnpaidCost( races.factories( race ), &total );
	addUnpaidCost( races.garrisons( race ), &total );
	addUnpaidCost( races.hardwareLabs( race ), &total );
	addUnpaidCost( races.pods( race ), &total );
	addUnpaidCost( races.mines( race ), &total );
	addUnpaidCost( races.missileEmplacements( race ), &total );
	addUnpaidCost( races.smelters( race ), &total );
	return total;
}

static const char* constructionTypeName( MachLog::ObjectType type )
{
	switch( type )
	{
		case MachLog::BEACON:              return "BEACON";
		case MachLog::FACTORY:             return "FACTORY";
		case MachLog::GARRISON:            return "GARRISON";
		case MachLog::HARDWARE_LAB:        return "HARDWARE_LAB";
		case MachLog::POD:                 return "POD";
		case MachLog::MINE:                return "MINE";
		case MachLog::MISSILE_EMPLACEMENT: return "MISSILE_EMPLACEMENT";
		case MachLog::SMELTER:             return "SMELTER";
		default:                           return "CONSTRUCTION";
	}
}

/* //////////////////////////////////////////////////////////////// */

MachLogAISensorReader::MachLogAISensorReader()
:	enemyArmy_( 0 ),
	nextIntelTime_( 0.0 ),
	contactSinceRefresh_( false )
{
}

void MachLogAISensorReader::noteEnemyContact()
{
	contactSinceRefresh_ = true;
}

const MachLogAISensorReader::MachineList& MachLogAISensorReader::readyMachines() const
{
	return ready_;
}

const MachLogAISensorReader::MachineList& MachLogAISensorReader::outMachines() const
{
	return out_;
}

void MachLogAISensorReader::read
(
	const MachLogAIController& controller, const MachLogAIDifficultyData::TierParams& params, MachLogAISensors* pS
)
{
	PRE( pS != NULL );
	const MachLogRaces& races = MachLogRaces::instance();
	const MachPhys::Race myRace = controller.race();
	const PhysAbsoluteTime timeNow = SimManager::instance().currentTime();
	const MachLogScore& score = races.score( myRace );

	pS->bmu_ = races.nBuildingMaterialUnits( myRace );

	// Income: BMUs mined over the last minute, from one sample at least 60s old (or the oldest).
	MinedSample sample;
	sample.time_ = timeNow;
	sample.mined_ = score.BMUsMined();
	if( minedSamples_.size() > 0 and minedSamples_.back().time_ > timeNow )
		minedSamples_.erase( minedSamples_.begin(), minedSamples_.end() );
	minedSamples_.push_back( sample );
	while( minedSamples_.size() >= 2 and minedSamples_[ 1 ].time_ <= timeNow - 60.0 )
		minedSamples_.erase( minedSamples_.begin() );
	const MinedSample& base = minedSamples_.front();
	const PhysRelativeTime span = timeNow - base.time_;
	pS->income_ = span > 0 ? ( sample.mined_ - base.mined_ ) * 60.0 / span : 0.0;

	int nMinesComplete = 0;
	for( MachLogRaces::Mines::const_iterator i = races.mines( myRace ).begin(); i != races.mines( myRace ).end(); ++i )
		if( (*i)->isComplete() )
			++nMinesComplete;
	pS->mines_ = nMinesComplete;
	pS->minesBuilding_ = races.mines( myRace ).size() - nMinesComplete;
	pS->economyRunning_ = score.BMUsMined() > 0;
	pS->carriers_ = races.resourceCarriers( myRace ).size();

	const MachLogPlanet::Sites& sites = MachLogPlanet::instance().sites();
	int nSurveyed = 0;
	for( size_t i = 0; i != sites.size(); ++i )
		if( sites[ i ]->hasBeenDiscoveredBy( myRace ) )
			++nSurveyed;
	pS->surveyed_ = nSurveyed;
	pS->known_ = controller.nKnownMineralSites();

	pS->army_ = races.aggressors( myRace ).size() + races.administrators( myRace ).size();
	pS->armyHome_ = 0;
	if( races.pods( myRace ).size() > 0 )
	{
		const MexPoint3d& podPosition = races.pods( myRace ).front()->position();
		const MATHEX_SCALAR sqrRadius = params.homeRadius_ * params.homeRadius_;
		for( MachLogRaces::Aggressors::const_iterator i = races.aggressors( myRace ).begin(); i != races.aggressors( myRace ).end(); ++i )
			if( (*i)->position().sqrEuclidianDistance( podPosition ) <= sqrRadius )
				++pS->armyHome_;
		for( MachLogRaces::Administrators::const_iterator i = races.administrators( myRace ).begin(); i != races.administrators( myRace ).end(); ++i )
			if( (*i)->position().sqrEuclidianDistance( podPosition ) <= sqrRadius )
				++pS->armyHome_;
	}
	pS->armyOut_ = pS->army_ - pS->armyHome_;
	pS->waveTarget_ = 0;

	// Strengths (the game's militaryStrength: cost x hit point ratio), and the machines out on
	// the rampage (the wave).
	pS->armyStrength_ = pS->readyStrength_ = pS->outStrength_ = 0.0;
	out_.erase( out_.begin(), out_.end() );
	ready_.erase( ready_.begin(), ready_.end() );
	{
		const MachLogRaces::Objects& objects = races.raceObjects( myRace );
		for( MachLogRaces::Objects::const_iterator i = objects.begin(); i != objects.end(); ++i )
		{
			const MachActor& actor = **i;
			if( not actor.objectIsMachine() or not isFightingMachine( actor.asMachine() ) or actor.isDead() )
				continue;
			const MachLogMachine& machine = actor.asMachine();
			pS->armyStrength_ += machine.militaryStrength();
			// The wave: every machine on the rampage, wherever it is (a wave just released is
			// still near home; judging only those already past HOME_RADIUS recalled whole waves
			// over their first straggler).
			if( machine.rampaging() )
			{
				pS->outStrength_ += machine.militaryStrength();
				out_.push_back( &machine );
			}
		}
	}
	pS->nearEnemyStrength_ = 0.0;
	pS->target_ = -1;
	pS->targetStrength_ = pS->targetHome_ = pS->targetDefence_ = 0.0;
	pS->advantage_ = 1.0;

	// What would leave if the gate opened now: fighting machines at home and not on the
	// rampage, in attack squads past any script delay with their minimum (at least one
	// machine). A tiered AI's reinforcements for a squad already out wait at home for the
	// next wave, so they count too. Only machines at home count, so ready <= armyHome.
	pS->ready_ = 0;
	pS->readySquads_ = 0;
	const bool tiered = controller.difficulty() != MachLog::AI_DIFFICULTY_ORIGINAL;
	const bool havePod = races.pods( myRace ).size() > 0;
	const MATHEX_SCALAR sqrHomeRadius = params.homeRadius_ * params.homeRadius_;
	const MachLogRaces::Squadrons& squadrons = races.squadrons( myRace );
	for( MachLogRaces::Squadrons::const_iterator i = squadrons.begin(); havePod and i != squadrons.end(); ++i )
	{
		const MachLogTaskAttackOperation* pOp = attackOperationOf( **i );
		if( pOp == NULL or pOp->initialDelayPending() )
			continue;
		if( pOp->isRampaging() )
		{
			if( not tiered )
				continue;
		}
		else
		{
			const int minimum = pOp->nMinimumMachines() > 1 ? pOp->nMinimumMachines() : 1;
			if( _STATIC_CAST( int, (*i)->machines().size() ) < minimum )
				continue;
		}
		const MexPoint3d& podPosition = races.pods( myRace ).front()->position();
		int nReady = 0;
		for( MachLogSquadron::Machines::const_iterator m = (*i)->machines().begin(); m != (*i)->machines().end(); ++m )
			if( isFightingMachine( **m ) and not (*m)->rampaging()
				and (*m)->position().sqrEuclidianDistance( podPosition ) <= sqrHomeRadius )
			{
				++nReady;
				ready_.push_back( *m );
				pS->readyStrength_ += (*m)->militaryStrength();
			}
		if( nReady > 0 )
		{
			pS->ready_ += nReady;
			++pS->readySquads_;
		}
	}

	// Enemy strength, as the tier's INTEL_MODE allows the AI to know it.
	bool refresh = false;
	switch( params.intelMode_ )
	{
		case MachLogAIDifficultyData::INTEL_FULL:
			refresh = true;
			break;
		case MachLogAIDifficultyData::INTEL_DELAYED:
			refresh = timeNow >= nextIntelTime_;
			break;
		case MachLogAIDifficultyData::INTEL_CONTACT:
		default:
			refresh = contactSinceRefresh_;
			break;
	}
	if( refresh )
	{
		int largest = 0;
		for( MachPhys::Race r = MachPhys::RED; r < MachPhys::N_RACES; r = static_cast< MachPhys::Race >( r + 1 ) )
			if( isHostile( myRace, r ) )
			{
				const int army = races.aggressors( r ).size() + races.administrators( r ).size();
				if( army > largest )
					largest = army;
			}
		enemyArmy_ = largest;
		nextIntelTime_ = timeNow + delayedIntelInterval;
		contactSinceRefresh_ = false;
	}
	pS->enemyArmy_ = enemyArmy_;

	// Threat: hostile fighting machines near our pod. What is at the door is always seen.
	int threat = 0;
	if( races.pods( myRace ).size() > 0 )
	{
		const MexPoint3d& podPosition = races.pods( myRace ).front()->position();
		const MATHEX_SCALAR sqrRadius = params.defendRadius_ * params.defendRadius_;
		for( MachPhys::Race r = MachPhys::RED; r < MachPhys::N_RACES; r = static_cast< MachPhys::Race >( r + 1 ) )
		{
			if( not isHostile( myRace, r ) )
				continue;
			for( MachLogRaces::Aggressors::const_iterator i = races.aggressors( r ).begin(); i != races.aggressors( r ).end(); ++i )
				if( not (*i)->isDead() and (*i)->position().sqrEuclidianDistance( podPosition ) <= sqrRadius )
					++threat;
			for( MachLogRaces::Administrators::const_iterator i = races.administrators( r ).begin(); i != races.administrators( r ).end(); ++i )
				if( not (*i)->isDead() and (*i)->position().sqrEuclidianDistance( podPosition ) <= sqrRadius )
					++threat;
		}
	}
	pS->threat_ = threat;

	pS->constructors_ = races.constructors( myRace ).size();
	int nMilitaryFactories = 0;
	for( MachLogRaces::Factories::const_iterator i = races.factories( myRace ).begin(); i != races.factories( myRace ).end(); ++i )
		if( (*i)->subType() == MachPhys::MILITARY )
			++nMilitaryFactories;
	pS->factories_ = nMilitaryFactories;
	pS->constructions_ = races.nConstructions( myRace );
	pS->score_ = score.grossScore();
	pS->milBuilt_ = score.militaryMachinesBuilt();
	pS->kills_ = score.otherMachinesDestroyed();
	pS->losses_ = score.myMachinesDestroyed();
}

/* //////////////////////////////////////////////////////////////// */

MachLogAIBrain::MachLogAIBrain( MachLogAIController* pController, MachLog::AIDifficulty difficulty )
:	pController_( pController ),
	difficulty_( difficulty ),
	state_( BOOTSTRAP ),
	stateSince_( SimManager::instance().currentTime() ),
	returnState_( BOOTSTRAP ),
	wavesLaunched_( 0 ),
	launched_( 0 ),
	noWaveSince_( SimManager::instance().currentTime() ),
	forcedWave_( false ),
	forcible_( 0 ),
	forcedExtra_( 0 ),
	keptHome_( 0 ),
	guard_( 0 ),
	windowSince_( 0.0 ),
	windowLeft_( 0.0 ),
	focusValid_( false ),
	collapseSince_( -1.0 ),
	threatClearSince_( -1.0 ),
	gateReportState_( N_STATES ),
	gateReportSquads_( 0 ),
	nextGateReportTime_( 0.0 ),
	nextDeferReportTime_( 0.0 ),
	factoryRaised_( false ),
	smelterRaised_( false ),
	labRaised_( false ),
	lastHold_( false ),
	target_( MachPhys::N_RACES ),
	unitStrength_( 0.0 ),
	attackOk_( true ),
	losing_( false ),
	outAdvantage_( 1.0 ),
	advReported_( true ),
	nextAdvReportTime_( 0.0 ),
	leanRequests_( 0 ),
	leaned_( 0 )
{
	PRE( pController != NULL );
	PRE( difficulty != MachLog::AI_DIFFICULTY_ORIGINAL );
	sensors_.bmu_ = 0;
	sensors_.income_ = 0.0;
	sensors_.mines_ = sensors_.minesBuilding_ = sensors_.carriers_ = sensors_.surveyed_ = sensors_.known_ = 0;
	sensors_.army_ = sensors_.armyHome_ = sensors_.armyOut_ = sensors_.ready_ = sensors_.readySquads_ = 0;
	sensors_.waveTarget_ = sensors_.enemyArmy_ = sensors_.threat_ = 0;
	sensors_.constructors_ = sensors_.factories_ = sensors_.constructions_ = 0;
	sensors_.score_ = sensors_.milBuilt_ = sensors_.kills_ = sensors_.losses_ = 0;
	sensors_.economyRunning_ = false;
	sensors_.armyStrength_ = sensors_.readyStrength_ = sensors_.outStrength_ = sensors_.nearEnemyStrength_ = 0.0;
	sensors_.target_ = -1;
	sensors_.targetStrength_ = sensors_.targetHome_ = sensors_.targetDefence_ = 0.0;
	sensors_.advantage_ = 1.0;
	updateGoal();

	TEST_INVARIANT;
}

MachLogAIBrain::~MachLogAIBrain()
{
	TEST_INVARIANT;
}

void MachLogAIBrain::CLASS_INVARIANT
{
	INVARIANT( pController_ != NULL );
	INVARIANT( state_ < N_STATES );
}

const MachLogAIDifficultyData::TierParams& MachLogAIBrain::params() const
{
	return MachLogAIDifficultyData::instance().params( difficulty_ );
}

PhysAbsoluteTime MachLogAIBrain::timeInState() const
{
	return SimManager::instance().currentTime() - stateSince_;
}

int MachLogAIBrain::waveTarget() const
{
	const MachLogAIDifficultyData::TierParams& p = params();
	const int target = p.waveSize_ + p.waveGrowth_ * wavesLaunched_;
	return target < p.waveMax_ ? target : p.waveMax_;
}

bool MachLogAIBrain::windowOpen() const
{
	return state_ == ASSAULT and SimManager::instance().currentTime() - windowSince_ < windowLeft_;
}

bool MachLogAIBrain::tooEarlyToAttack() const
{
	return SimManager::instance().currentTime() < params().firstAssaultNotBefore_;
}

/* //////////////////////////////////////////////////////////////// */

void MachLogAIBrain::update( MachLogAIController::ProductionList* pConstructionList )
{
	PRE( pConstructionList != NULL );
	const MachLogAIDifficultyData::TierParams& p = params();
	const PhysAbsoluteTime timeNow = SimManager::instance().currentTime();

	reader_.read( *pController_, p, &sensors_ );
	sensors_.waveTarget_ = waveTarget();
	intel_.update( pController_->race(), p.intelMode_, p.homeRadius_, p.defendRadius_ );
	assessForces();
	assessForcedWave();

	// Conditions that must hold for a while before they count.
	const bool collapsed = sensors_.bmu_ < p.recoverBank_ and sensors_.income_ <= 0.0
		and ( sensors_.mines_ == 0 or sensors_.carriers_ == 0 );
	if( not collapsed )
		collapseSince_ = -1.0;
	else if( collapseSince_ < 0.0 )
		collapseSince_ = timeNow;

	if( sensors_.threat_ != 0 )
		threatClearSince_ = -1.0;
	else if( threatClearSince_ < 0.0 )
		threatClearSince_ = timeNow;

	for( size_t i = 0; i != nTransitions(); ++i )
	{
		const TransitionDef& t = transitions_[ i ];
		if( t.from_ != state_ )
			continue;
		if( t.to_ != DEFEND and timeInState() < p.minStateTime_ )
			continue;
		string why;
		if( t.guard_( *this, &why ) )
		{
			enterState( t.to_, t, why );
			break;
		}
	}

	refreshProductionFocus();
	reportProductionFocus();
	reportAdvantage();
	applyConstructionPriorities( pConstructionList );
	applyDefCon();
	reportGate();

	const bool hold = economyHold();
	if( hold != lastHold_ )
	{
		lastHold_ = hold;
		if( MachLogAITelemetry::enabled() )
		{
			if( not hold )
				decide( "hold", format( "non-economy production and research released in %s (bank %d, %s)", stateId( state_ ),
					sensors_.bmu_, sensors_.economyRunning_ ? "ore delivered" : "no ore delivered yet" ) );
			else if( state_ == RECOVER )
				decide( "hold", format( "all non-economy production and research held: rebuilding income (bank %d)", sensors_.bmu_ ) );
			else
				decide( "hold", format( "non-economy production and research held: bank %d <= reserve %d and no ore delivered yet",
					sensors_.bmu_, p.economyReserve_ ) );
		}
	}

	updateGoal();

	if( MachLogAITelemetry::enabled() )
		writeTick();
}

void MachLogAIBrain::enterState( State newState, const TransitionDef& t, const string& why )
{
	const State oldState = state_;
	const PhysAbsoluteTime timeNow = SimManager::instance().currentTime();
	if( newState == DEFEND )
		returnState_ = ( oldState == RECOVER ) ? BUILD_UP : oldState;

	// The wave's gate window pauses while the base is defended and ends with the assault.
	if( oldState == ASSAULT )
	{
		windowLeft_ -= timeNow - windowSince_;
		if( windowLeft_ < 0.0 or newState != DEFEND )
			windowLeft_ = 0.0;
		// The assault is over (a trip to DEFEND resumes it): the clock for ATTACK_TIMEOUT starts.
		if( newState != DEFEND )
		{
			noWaveSince_ = timeNow;
			forcedWave_ = false;
		}
	}

	// A return from DEFEND resumes the wave in progress; any other entry releases a new one.
	const bool newWave = newState == ASSAULT and oldState != DEFEND;
	if( newState == ASSAULT )
	{
		windowSince_ = timeNow;
		if( newWave )
		{
			++wavesLaunched_;
			forcedWave_ = t.guard_ == &MachLogAIBrain::forcedAttack;
			launched_ = forcedWave_ ? forcible_ - guard_ : sensors_.ready_;
			// The forced wave's home guard stays for its window (see isHomeGuard()).
			guardIds_.erase( guardIds_.begin(), guardIds_.end() );
			if( forcedWave_ )
				for( size_t g = 0; g != guardPick_.size(); ++g )
					guardIds_.push_back( _STATIC_CAST( unsigned long, guardPick_[ g ]->id() ) );
			windowLeft_ = params().assaultWindow_;
		}
	}

	state_ = newState;
	stateSince_ = timeNow;
	lastWhy_ = why;

	// A losing wave comes home (its target is chosen afresh for the next wave).
	if( t.guard_ == &MachLogAIBrain::waveLosing )
		recallWave();

	if( MachLogAITelemetry::enabled() )
	{
		MachLogAITelemetry::instance().transition( pController_->race(), stateId( oldState ), stateId( newState ), why,
			_STATIC_CAST( int, &t - transitions_ ) );
		if( newWave and forcedWave_ )
			decide( "assault", format( "wave %d released (forced attack): %s, target %s",
				wavesLaunched_, why.c_str(),
				target_ < MachPhys::N_RACES ? MachLogAITelemetry::raceName( target_ ) : "none (nearest enemy)" ) );
		else if( newWave )
			decide( "assault", format( "wave %d released: %d machines in %d squads (%s), target %s",
				wavesLaunched_, sensors_.ready_, sensors_.readySquads_, t.label_,
				target_ < MachPhys::N_RACES ? MachLogAITelemetry::raceName( target_ ) : "none (nearest enemy)" ) );
		else if( newState == DEFEND )
			decide( "defend", format( "%d enemies within %.0fm of the pod: defending", sensors_.threat_, params().defendRadius_ ) );
		else if( newState == RECOVER )
			decide( "recover", format( "bank %d, income %.0f with %d mines complete and %d carriers: holding non-economy spending to rebuild income%s",
				sensors_.bmu_, sensors_.income_, sensors_.mines_, sensors_.carriers_,
				params().recoverStipend_ ? "; stipend active (1 BMU per broke payment on mines, smelters, locators, carriers, first constructors)" : "" ) );
	}
}

void MachLogAIBrain::refreshProductionFocus()
{
	const MachLogRaces& races = MachLogRaces::instance();
	const MachPhys::Race myRace = pController_->race();
	const MachLogRaces::Squadrons& squadrons = races.squadrons( myRace );
	const MachLogRaces::Factories& factories = races.factories( myRace );
	const int focus = params().productionFocus_;

	focus_.erase( focus_.begin(), focus_.end() );
	for( size_t i = 0; i != squadrons.size() and _STATIC_CAST( int, focus_.size() ) < focus; ++i )
	{
		const MachLogSquadron& squad = *squadrons[ i ];
		if( attackOperationOf( squad ) == NULL )
			continue;
		// Incomplete (a squad retired by DO wants nothing) and buildable now: a squad blocked
		// by missing tech is passed over so production never stalls behind it.
		MachLogProductionUnit prod;
		if( not squad.firstMissingMachine( &prod ) )
			continue;
		bool buildable = false;
		for( MachLogRaces::Factories::const_iterator f = factories.begin(); f != factories.end() and not buildable; ++f )
			buildable = (*f)->isAllowedToBuild( prod.type(), prod.subType(), prod.hwLevel(), prod.weaponCombo() );
		if( buildable )
			focus_.push_back( i );
	}
	focusValid_ = true;
}

void MachLogAIBrain::reportProductionFocus()
{
	if( focus_ == reportedFocus_ )
		return;
	reportedFocus_ = focus_;
	if( not MachLogAITelemetry::enabled() )
		return;

	const MachLogRaces::Squadrons& squadrons = MachLogRaces::instance().squadrons( pController_->race() );
	string text;
	for( size_t i = 0; i != focus_.size(); ++i )
	{
		const MachLogSquadron& squad = *squadrons[ focus_[ i ] ];
		MachLogProductionUnit prod;
		squad.firstMissingMachine( &prod );
		if( text.length() > 0 )
			text += ", ";
		text += format( "squad %d (%d of %d, next %s L%d)", focus_[ i ], _STATIC_CAST( int, squad.machines().size() ),
			squad.totalDesiredMachines(), machineTypeName( prod.type(), prod.subType() ), prod.hwLevel() );
	}
	if( text.length() == 0 )
		decide( "production", "no attack squad can be built now" );
	else
		decide( "production", "attack squads in production: " + text );
}

bool MachLogAIBrain::squadMayRequestMachine( int squadIndex )
{
	const MachLogRaces::Squadrons& squadrons = MachLogRaces::instance().squadrons( pController_->race() );
	if( squadIndex < 0 or squadIndex >= _STATIC_CAST( int, squadrons.size() ) or attackOperationOf( *squadrons[ squadIndex ] ) == NULL )
		return true;
	// Before the first tick the set has not been worked out yet.
	if( not focusValid_ )
		refreshProductionFocus();
	for( size_t i = 0; i != focus_.size(); ++i )
		if( focus_[ i ] == squadIndex )
			return true;
	return false;
}

void MachLogAIBrain::applyConstructionPriorities( MachLogAIController::ProductionList* pConstructionList )
{
	const MachLogRaces& races = MachLogRaces::instance();
	const MachPhys::Race myRace = pController_->race();
	const MachLogAIDifficultyData::TierParams& p = params();
	const bool everyMineUrgent = mineRequestsUrgent();

	// The race's existing factories and smelters include those still being built.
	bool haveMilitaryFactory = false;
	for( MachLogRaces::Factories::const_iterator i = races.factories( myRace ).begin(); i != races.factories( myRace ).end(); ++i )
		if( (*i)->subType() == MachPhys::MILITARY )
			haveMilitaryFactory = true;
	const bool haveSmelter = races.smelters( myRace ).size() > 0;
	const bool haveHardwareLab = races.hardwareLabs( myRace ).size() > 0;
	// Every mine counts towards the first PRIORITY_MINES; only complete ones call for a smelter.
	const int nMines = races.mines( myRace ).size();
	int nMinesComplete = 0;
	for( MachLogRaces::Mines::const_iterator i = races.mines( myRace ).begin(); i != races.mines( myRace ).end(); ++i )
		if( (*i)->isComplete() )
			++nMinesComplete;

	int mineRank = nMines;
	bool factoryRaised = false;
	bool smelterRaised = false;
	bool labRaised = false;

	for( MachLogAIController::ProductionList::iterator i = pConstructionList->begin(); i != pConstructionList->end(); ++i )
	{
		MachLogProductionUnit& unit = **i;
		int wanted = unit.priority();
		if( unit.type() == MachLog::MINE )
		{
			wanted = ( everyMineUrgent or mineRank < p.priorityMines_ ) ? 3 : 0;
			++mineRank;
			if( wanted == 3 and unit.priority() < 3 and MachLogAITelemetry::enabled() )
				decideAt( "mine", format( "mine request moved ahead (%s, %d mines built)",
					everyMineUrgent ? "rebuilding income" : "within the first PRIORITY_MINES", nMines ), unit.globalTransform().position() );
		}
		else if( unit.type() == MachLog::FACTORY and unit.subType() == MachPhys::MILITARY )
		{
			wanted = 0;
			if( not haveMilitaryFactory and not factoryRaised )
			{
				wanted = 2;
				factoryRaised = true;
				if( not factoryRaised_ and MachLogAITelemetry::enabled() )
					decideAt( "construction", format( "military factory moved ahead of the base buildings: %d mines, no military factory yet", nMines ),
						unit.globalTransform().position() );
			}
		}
		else if( unit.type() == MachLog::SMELTER )
		{
			wanted = 0;
			if( nMinesComplete >= 2 and not haveSmelter and not smelterRaised )
			{
				wanted = 1;
				smelterRaised = true;
				if( not smelterRaised_ and MachLogAITelemetry::enabled() )
					decideAt( "construction", format( "smelter moved ahead: %d mines complete and no smelter to store ore", nMinesComplete ),
						unit.globalTransform().position() );
			}
		}
		else if( unit.type() == MachLog::HARDWARE_LAB and not haveHardwareLab and not labRaised )
		{
			// Tech gates most attack squads' later machines, so the first lab is not left last.
			wanted = 1;
			labRaised = true;
			if( not labRaised_ and MachLogAITelemetry::enabled() )
				decideAt( "construction", "hardware lab moved ahead: no hardware lab yet", unit.globalTransform().position() );
		}

		if( wanted != unit.priority() )
			unit.priority( wanted );
	}

	factoryRaised_ = factoryRaised;
	smelterRaised_ = smelterRaised;
	labRaised_ = labRaised;
}

void MachLogAIBrain::applyDefCon()
{
	MachLogRaces& races = MachLogRaces::instance();
	const MachPhys::Race myRace = pController_->race();

	MachLog::DefCon wanted = MachLog::DEFCON_LOW;
	if( state_ == DEFEND )
		wanted = MachLog::DEFCON_HIGH;
	else if( state_ == ASSAULT )
		wanted = params().assaultDefCon_;

	const MachLog::DefCon current = races.defCon( myRace );
	if( current != wanted )
	{
		races.defCon( myRace, wanted );
		if( MachLogAITelemetry::enabled() )
			decide( "defcon", format( "DefCon %s -> %s for %s", MachLogAITelemetry::defConName( current ),
				MachLogAITelemetry::defConName( wanted ), stateId( state_ ) ) );
	}
}

void MachLogAIBrain::reportGate()
{
	// The squads held are those the sensors say would leave now; logged when that or the
	// state changes, and not more than once a minute.
	const int held = attackGateOpen() ? 0 : sensors_.readySquads_;
	if( held == 0 or ( state_ == gateReportState_ and held == gateReportSquads_ ) )
		return;
	const PhysAbsoluteTime timeNow = SimManager::instance().currentTime();
	if( timeNow < nextGateReportTime_ )
		return;
	gateReportState_ = state_;
	gateReportSquads_ = held;
	nextGateReportTime_ = timeNow + gateReportInterval;
	if( MachLogAITelemetry::enabled() )
		decide( "gate", format( "attack gate closed in %s: holding %d ready squads, %d machines ready of wave target %d",
			stateId( state_ ), held, sensors_.ready_, sensors_.waveTarget_ ) );
}

void MachLogAIBrain::updateGoal()
{
	const MachLogAIDifficultyData::TierParams& p = params();
	switch( state_ )
	{
		case BOOTSTRAP:
			goal_ = format( "Get income running: %d/%d mines complete (%d building), %d/%d carriers",
				sensors_.mines_, p.bootstrapMines_, sensors_.minesBuilding_, sensors_.carriers_, p.bootstrapCarriers_ );
			break;
		case BUILD_UP:
			goal_ = format( "Massing wave %d: %d/%d machines ready", wavesLaunched_ + 1, sensors_.ready_, sensors_.waveTarget_ );
			if( target_ < MachPhys::N_RACES )
				goal_ += format( ", target %s (strength %.0f x advantage %.2f vs %.0f at home)", MachLogAITelemetry::raceName( target_ ),
					sensors_.readyStrength_, sensors_.advantage_, sensors_.targetStrength_ );
			if( tooEarlyToAttack() )
				goal_ += format( ", no assault before %s", clockText( p.firstAssaultNotBefore_ ).c_str() );
			if( p.attackTimeout_ > 0.0 )
			{
				const PhysRelativeTime left = p.attackTimeout_ - timeWithoutWave();
				goal_ += left > 0.0 ? format( ", forced attack in %s", clockText( left ).c_str() )
					: format( ", forced attack due (%d machines, %d to keep home, %d must go)", forcible_, guard_, p.waveMin_ );
			}
			break;
		case ASSAULT:
			goal_ = format( "Wave %d attacking %s: %d machines out (strength %.0f vs %.0f near), %d massing at home", wavesLaunched_,
				target_ < MachPhys::N_RACES ? MachLogAITelemetry::raceName( target_ ) : "the nearest enemy",
				sensors_.armyOut_, sensors_.outStrength_, sensors_.nearEnemyStrength_, sensors_.armyHome_ );
			break;
		case DEFEND:
			goal_ = format( "Base under attack: %d enemies near the pod", sensors_.threat_ );
			break;
		case RECOVER:
		default:
			goal_ = format( "Economy collapsed: rebuilding income, %d mines complete (%d building), %d carriers",
				sensors_.mines_, sensors_.minesBuilding_, sensors_.carriers_ );
			break;
	}
}

void MachLogAIBrain::decide( const char* kind, const string& text )
{
	MachLogAITelemetry::instance().decision( pController_->race(), kind, text );
}

void MachLogAIBrain::decideAt( const char* kind, const string& text, const MexPoint3d& position )
{
	MachLogAITelemetry::instance().decision( pController_->race(), kind, text, position.x(), position.y() );
}

void MachLogAIBrain::writeTick() const
{
	MachLogAITelemetry::instance().tick( pController_->race(), stateId( state_ ), stateSince_, goal_, sensors_,
		holdsProduction( MachLog::AGGRESSOR ), attackGateOpen(), MachLogRaces::instance().defCon( pController_->race() ) );
}

/* //////////////////////////////////////////////////////////////// */
// Fighting smart: intel, target choice, the advantage check, retreat and counter-leaning
// production. Tiered AIs only (an ORIGINAL AI has no brain).

static MachLogTaskAttackOperation* mutableAttackOperationOf( MachLogSquadron& squad )
{
	return _CONST_CAST( MachLogTaskAttackOperation*, attackOperationOf( squad ) );
}

// Something a wave may be sent at: a live machine out in the open, or a building.
static bool attackable( const MachActor& actor )
{
	if( actor.isDead() )
		return false;
	if( actor.objectIsMachine() )
		return not actor.asMachine().insideBuilding() and not actor.asMachine().camouflaged();
	return actor.objectIsConstruction();
}

double MachLogAIBrain::raceStrength( const MachLogAIIntel::RaceIntel& intel ) const
{
	// CONTACT knows only the head count: each counts as one of our own machines.
	if( intel.countsOnly_ )
		return intel.armyCount_ * unitStrength_;
	// Turrets are fixed, can be outranged or flanked and cover only part of a base: they count
	// x DEFENCE_WEIGHT.
	return intel.armyStrength_ + params().defenceWeight_ * intel.defenceStrength_;
}

void MachLogAIBrain::assessForces()
{
	const MachLogAIDifficultyData::TierParams& p = params();
	const MachLogRaces& races = MachLogRaces::instance();
	const MachPhys::Race myRace = pController_->race();

	// Our side, by kind.
	armyComp_.erase( armyComp_.begin(), armyComp_.end() );
	readyComp_.erase( readyComp_.begin(), readyComp_.end() );
	outComp_.erase( outComp_.begin(), outComp_.end() );
	int nArmy = 0;
	for( MachLogRaces::Aggressors::const_iterator i = races.aggressors( myRace ).begin(); i != races.aggressors( myRace ).end(); ++i )
		if( not (*i)->isDead() )
		{
			MachLogAIIntel::add( &armyComp_, **i );
			++nArmy;
		}
	for( MachLogRaces::Administrators::const_iterator i = races.administrators( myRace ).begin(); i != races.administrators( myRace ).end(); ++i )
		if( not (*i)->isDead() )
		{
			MachLogAIIntel::add( &armyComp_, **i );
			++nArmy;
		}
	const MachLogAISensorReader::MachineList& ready = reader_.readyMachines();
	for( size_t i = 0; i != ready.size(); ++i )
		MachLogAIIntel::add( &readyComp_, *ready[ i ] );
	const MachLogAISensorReader::MachineList& out = reader_.outMachines();
	for( size_t i = 0; i != out.size(); ++i )
		MachLogAIIntel::add( &outComp_, *out[ i ] );
	unitStrength_ = nArmy > 0 ? sensors_.armyStrength_ / nArmy : 0.0;

	// The target is chosen while the wave masses and kept for the wave (in ASSAULT, or in a
	// DEFEND that returns to it) unless that race is gone.
	const bool locked = state_ == ASSAULT or ( state_ == DEFEND and returnState_ == ASSAULT );
	const bool targetGone = target_ < MachPhys::N_RACES
		and not ( intel_.race( target_ ).hostile_ and intel_.race( target_ ).known_ and intel_.race( target_ ).alive_ );
	if( not locked )
		chooseTarget( "massing the next wave" );
	else if( targetGone )
		chooseTarget( "the wave's target is gone" );

	// The advantage check for releasing the next wave.
	const MachLogAIIntel::Composition& wave = readyComp_.empty() ? armyComp_ : readyComp_;
	if( target_ >= MachPhys::N_RACES )
	{
		attackOk_ = true;
		attackWhy_ = "no enemy known, so no advantage check";
		sensors_.target_ = -1;
		sensors_.targetStrength_ = sensors_.targetHome_ = sensors_.targetDefence_ = 0.0;
		sensors_.advantage_ = 1.0;
	}
	else
	{
		// Only what defends the target's base counts: its fighting machines within HOME_RADIUS
		// of its base plus its turrets there (x DEFENCE_WEIGHT), as this tier's intel last saw them (FULL live,
		// DELAYED up to 120 s old). CONTACT has no positions, only the head count, so it keeps
		// comparing with the whole army.
		const MachLogAIIntel::RaceIntel& ti = intel_.race( target_ );
		const double home = ti.countsOnly_ ? raceStrength( ti ) : ti.homeStrength_;
		const double defencesFull = ti.countsOnly_ ? 0.0 : ti.defenceStrength_;
		const double defences = p.defenceWeight_ * defencesFull;
		const double theirs = home + defences;
		const double adv = ti.countsOnly_ ? 1.0 : MachLogAIIntel::advantage( wave, ti.homeComposition_ );
		const double ours = sensors_.readyStrength_ * adv;
		const double need = p.attackAdvantage_ * theirs;
		attackOk_ = ours >= need;
		if( ti.countsOnly_ )
			attackWhy_ = format( "wave strength %.0f %s %.2f x %s's %d machines (head count only, anywhere) x %.0f each = %.0f",
				ours, attackOk_ ? ">=" : "<", p.attackAdvantage_, MachLogAITelemetry::raceName( target_ ), ti.armyCount_,
				unitStrength_, theirs );
		else
			attackWhy_ = format( "wave strength %.0f x advantage %.2f = %.0f %s %.2f x %s at home %.0f (army at home %.0f in %d machines, defences %.0f x weight %.2f = %.0f; %d of %d machines out in the field not counted)",
				sensors_.readyStrength_, adv, ours, attackOk_ ? ">=" : "<", p.attackAdvantage_, MachLogAITelemetry::raceName( target_ ),
				theirs, home, ti.homeCount_, defencesFull, p.defenceWeight_, defences, ti.armyCount_ - ti.homeCount_, ti.armyCount_ );
		sensors_.target_ = target_;
		sensors_.targetStrength_ = theirs;
		sensors_.targetHome_ = home;
		sensors_.targetDefence_ = defences;
		sensors_.advantage_ = adv;
	}

	// The wave out against the hostiles near it, as the wave itself sees them (every tier).
	nearComp_.erase( nearComp_.begin(), nearComp_.end() );
	double near = 0.0;
	double nearMachines = 0.0;
	double nearTurrets = 0.0;
	if( not out.empty() )
	{
		const MATHEX_SCALAR sqrEngage = engageRadius * engageRadius;
		for( MachPhys::Race r = MachPhys::RED; r < MachPhys::N_RACES; r = static_cast< MachPhys::Race >( r + 1 ) )
		{
			if( not isHostile( myRace, r ) )
				continue;
			const MachLogRaces::Objects& theirs = races.raceObjects( r );
			for( MachLogRaces::Objects::const_iterator t = theirs.begin(); t != theirs.end(); ++t )
			{
				const MachActor& them = **t;
				if( them.isDead() or not them.objectIsCanAttack() )
					continue;
				if( not ( MachLogAIIntel::isFightingMachine( them ) or them.objectType() == MachLog::MISSILE_EMPLACEMENT ) )
					continue;
				const int strength = them.militaryStrength();
				if( strength <= 0 )
					continue;
				const MexPoint2d where( them.position() );
				for( size_t i = 0; i != out.size(); ++i )
					if( where.sqrEuclidianDistance( MexPoint2d( out[ i ]->position() ) ) <= sqrEngage )
					{
						if( them.objectType() == MachLog::MISSILE_EMPLACEMENT )
							nearTurrets += strength;
						else
							nearMachines += strength;
						MachLogAIIntel::add( &nearComp_, them );
						break;
					}
			}
		}
	}
	near = nearMachines + nearTurrets;
	sensors_.nearEnemyStrength_ = near;
	outAdvantage_ = MachLogAIIntel::advantage( outComp_, nearComp_ );
	const double outEffective = sensors_.outStrength_ * outAdvantage_;
	losing_ = p.retreatRatio_ > 0.0 and near > 0.0 and outEffective < p.retreatRatio_ * near;
	if( losing_ )
		losingWhy_ = format( "%d machines on the rampage: strength %.0f x advantage %.2f = %.0f < %.2f x enemy strength within %.0fm of them %.0f (machines %.0f + turrets %.0f)",
			_STATIC_CAST( int, out.size() ), sensors_.outStrength_, outAdvantage_, outEffective, p.retreatRatio_, engageRadius, near,
			nearMachines, nearTurrets );
}

void MachLogAIBrain::chooseTarget( const char* why )
{
	// Value = matchup advantage of our army over the race's army + defences, per unit of its
	// strength (defences x DEFENCE_WEIGHT), weighted by distance: the weakest, best-countered, nearest race first.
	const MachLogAIIntel::Composition& ours = armyComp_;
	MachPhys::Race best = MachPhys::N_RACES;
	double bestValue = -1.0;
	double currentValue = -1.0;
	string candidates;
	for( MachPhys::Race r = MachPhys::RED; r < MachPhys::N_RACES; r = static_cast< MachPhys::Race >( r + 1 ) )
	{
		const MachLogAIIntel::RaceIntel& ti = intel_.race( r );
		if( not ti.hostile_ or not ti.known_ or not ti.alive_ )
			continue;
		const double strength = raceStrength( ti );
		const double adv = ti.countsOnly_ ? 1.0 : MachLogAIIntel::advantage( ours, ti.composition_ );
		const double weight = 1.0 / ( 1.0 + ti.distance_ / targetDistanceScale );
		const double value = 1000.0 * adv / ( strength > 1.0 ? strength : 1.0 ) * weight;
		if( candidates.length() > 0 )
			candidates += "; ";
		if( ti.countsOnly_ )
			candidates += format( "%s %.2f = advantage %.2f / strength %.0f (head count only) x distance weight %.2f (%.0fm)",
				MachLogAITelemetry::raceName( r ), value, adv, strength, weight, ti.distance_ );
		else
			candidates += format( "%s %.2f = advantage %.2f / strength %.0f (army %.0f + defences %.0f x weight %.2f) x distance weight %.2f (%.0fm)",
				MachLogAITelemetry::raceName( r ), value, adv, strength, ti.armyStrength_, ti.defenceStrength_, params().defenceWeight_, weight, ti.distance_ );
		if( r == target_ )
			currentValue = value;
		if( value > bestValue )
		{
			bestValue = value;
			best = r;
		}
	}
	// A small margin before switching, so two near-equal races do not swap every tick.
	if( best != target_ and target_ < MachPhys::N_RACES and currentValue >= 0.0 and bestValue < currentValue * 1.1 )
		best = target_;
	if( best == target_ )
		return;
	target_ = best;
	targetWhy_ = candidates;
	if( MachLogAITelemetry::enabled() )
	{
		if( best >= MachPhys::N_RACES )
			decide( "target", format( "%s: no hostile race known, waves go for the nearest enemy", why ) );
		else
		{
			MexPoint2d base = intel_.race( best ).base_;
			decideAt( "target", format( "%s: target %s (value = 1000 x advantage / strength x distance weight): %s",
				why, MachLogAITelemetry::raceName( best ), candidates.c_str() ), MexPoint3d( base.x(), base.y(), 0 ) );
		}
	}
}

void MachLogAIBrain::reportAdvantage()
{
	const MachLogAIDifficultyData::TierParams& p = params();
	const bool wouldGo = state_ == BUILD_UP and not tooEarlyToAttack() and timeInState() >= p.minStateTime_
		and ( sensors_.ready_ >= sensors_.waveTarget_ or ( timeInState() >= p.buildUpTimeout_ and sensors_.ready_ >= p.waveMin_ ) );
	if( not wouldGo )
		return;
	const PhysAbsoluteTime timeNow = SimManager::instance().currentTime();
	if( attackOk_ == advReported_ and ( attackOk_ or timeNow < nextAdvReportTime_ ) )
		return;
	advReported_ = attackOk_;
	nextAdvReportTime_ = timeNow + advantageReportInterval;
	if( MachLogAITelemetry::enabled() )
		decide( "advantage", format( "%s wave %d (%d machines ready): %s", attackOk_ ? "advantage regained for" : "holding",
			wavesLaunched_ + 1, sensors_.ready_, attackWhy_.c_str() ) );
}

void MachLogAIBrain::recallWave()
{
	MachLogRaces& races = MachLogRaces::instance();
	MachLogRaces::Squadrons& squadrons = races.squadrons( pController_->race() );
	int nMachines = 0;
	int nSquads = 0;
	for( MachLogRaces::Squadrons::iterator i = squadrons.begin(); i != squadrons.end(); ++i )
	{
		MachLogTaskAttackOperation* pOp = mutableAttackOperationOf( **i );
		if( pOp == NULL or not pOp->isRampaging() )
			continue;
		for( MachLogSquadron::Machines::const_iterator m = (*i)->machines().begin(); m != (*i)->machines().end(); ++m )
			if( (*m)->rampaging() )
				++nMachines;
		pOp->recallToAssemblyPoint();
		++nSquads;
	}
	if( MachLogAITelemetry::enabled() )
		decide( "retreat", format( "wave %d is losing, recalled to the assembly points: %d machines in %d squads (%s)",
			wavesLaunched_, nMachines, nSquads, losingWhy_.c_str() ) );
}

MachPhys::Race MachLogAIBrain::targetRace() const
{
	return target_;
}

double MachLogAIBrain::squadScoreAgainst( const MachLogSquadron& squad, const MachLogAIKind& target )
{
	MachLogAIMatchups& matchups = MachLogAIMatchups::instance();
	double sum = 0.0;
	double weight = 0.0;
	for( MachLogSquadron::Machines::const_iterator m = squad.machines().begin(); m != squad.machines().end(); ++m )
	{
		MachLogAIKind kind;
		if( not (*m)->rampaging() or not (*m)->objectIsCanAttack() or not MachLogAIMatchups::kindOf( **m, &kind ) )
			continue;
		const double w = (*m)->militaryStrength() > 0 ? (*m)->militaryStrength() : 1;
		sum += w * matchups.score( kind, target );
		weight += w;
	}
	return weight > 0.0 ? sum / weight : 1.0;
}

bool MachLogAIBrain::steerSquadTarget( const MachLogSquadron& squad, const MachActor& lead, MachActor* pNearest, MachActor** ppTarget )
{
	PRE( ppTarget != NULL );
	if( target_ >= MachPhys::N_RACES or not lead.objectIsCanAttack() )
		return false;
	// Anything already close enough to fight is fought: the wave does not walk past it.
	if( pNearest != NULL and MexPoint2d( pNearest->position() ).sqrEuclidianDistance( MexPoint2d( lead.position() ) ) <= engageRadius * engageRadius )
		return false;

	const MachLogCanAttack& canAttack = lead.asCanAttack();
	const MexPoint2d from( lead.position() );
	const MachLogRaces::Objects& objects = MachLogRaces::instance().raceObjects( target_ );
	MachActor* pBest = NULL;
	double bestCost = 0.0;
	for( MachLogRaces::Objects::const_iterator i = objects.begin(); i != objects.end(); ++i )
	{
		MachActor& candidate = **i;
		MachLogAIKind kind;
		if( not attackable( candidate ) or not MachLogAIMatchups::kindOf( candidate, &kind ) or not canAttack.canFireAt( candidate ) )
			continue;
		// Nearest first, made nearer by a better matchup (cost = distance / sqrt( score )).
		const double cost = from.euclidianDistance( MexPoint2d( candidate.position() ) ) / std::sqrt( squadScoreAgainst( squad, kind ) );
		if( pBest == NULL or cost < bestCost )
		{
			pBest = &candidate;
			bestCost = cost;
		}
	}
	if( pBest == NULL )
		return false;
	*ppTarget = pBest;
	return true;
}

MachActor* MachLogAIBrain::preferredTargetFor( const MachLogMachine& machine )
{
	MachLogAIKind kind;
	if( target_ >= MachPhys::N_RACES or not machine.objectIsCanAttack() or not MachLogAIMatchups::kindOf( machine, &kind ) )
		return NULL;
	const MachLogCanAttack& canAttack = machine.asCanAttack();
	const MATHEX_SCALAR range = canAttack.getMaximumWeaponRange();
	const MATHEX_SCALAR reach = range + preferredReach;
	const MexPoint2d from( machine.position() );
	MachLogAIMatchups& matchups = MachLogAIMatchups::instance();
	const MachLogRaces::Objects& objects = MachLogRaces::instance().raceObjects( target_ );
	MachActor* pBest = NULL;
	double bestValue = 0.0;
	for( MachLogRaces::Objects::const_iterator i = objects.begin(); i != objects.end(); ++i )
	{
		MachActor& candidate = **i;
		if( not attackable( candidate ) )
			continue;
		const MATHEX_SCALAR sqrDistance = from.sqrEuclidianDistance( MexPoint2d( candidate.position() ) );
		if( sqrDistance > reach * reach )
			continue;
		MachLogAIKind targetKind;
		if( not MachLogAIMatchups::kindOf( candidate, &targetKind ) or not canAttack.canFireAt( candidate ) )
			continue;
		// Best matchup, then nearest: an outranging machine takes the turret, a brawler the tank.
		const double value = matchups.score( kind, targetKind ) / ( 1.0 + std::sqrt( sqrDistance ) / ( range > 1.0 ? range : 1.0 ) );
		if( pBest == NULL or value > bestValue )
		{
			pBest = &candidate;
			bestValue = value;
		}
	}
	return pBest;
}

double MachLogAIBrain::counterScore( const MachLogAIKind& kind, const MachLogAIIntel::Composition& theirs )
{
	MachLogAIMatchups& matchups = MachLogAIMatchups::instance();
	double sum = 0.0;
	double weight = 0.0;
	for( MachLogAIIntel::Composition::const_iterator t = theirs.begin(); t != theirs.end(); ++t )
	{
		sum += t->strength_ * matchups.advantage( kind, t->kind_ );
		weight += t->strength_;
	}
	return weight > 0.0 ? sum / weight : 1.0;
}

namespace
{
	struct LeanCandidate
	{
		MachLog::ObjectType		type_;
		int						subType_;
		int						hwLevel_;
		int						swLevel_;
		MachPhys::WeaponCombo	combo_;
	};
}

static bool someFactoryCanBuild( MachPhys::Race race, const LeanCandidate& c )
{
	const MachLogRaces::Factories& factories = MachLogRaces::instance().factories( race );
	for( MachLogRaces::Factories::const_iterator f = factories.begin(); f != factories.end(); ++f )
		if( (*f)->isAllowedToBuild( c.type_, c.subType_, c.hwLevel_, c.combo_ ) )
			return true;
	return false;
}

// Every make of this machine type (sub type, hardware level, weapon combo) at this software level.
static void sameTypeVariants( MachLog::ObjectType type, int swLevel, ctl_vector< LeanCandidate >* pOut )
{
	const MachPhysLevels& levels = MachPhysLevels::instance();
	const int nSubTypes = type == MachLog::AGGRESSOR ? MachPhys::NINJA + 1 : MachPhys::COMMANDER + 1;
	for( int sub = 0; sub != nSubTypes; ++sub )
		for( int hw = 1; hw <= 5; ++hw )
		{
			MachPhysLegalWeaponCombos::LegalWeaponCombos combos;
			if( type == MachLog::AGGRESSOR )
			{
				const MachPhys::AggressorSubType s = _STATIC_CAST( MachPhys::AggressorSubType, sub );
				if( not levels.levelValid( s, hw, swLevel ) )
					continue;
				combos = MachPhysLegalWeaponCombos::instance().legalWeaponCombos( s, hw );
			}
			else
			{
				const MachPhys::AdministratorSubType s = _STATIC_CAST( MachPhys::AdministratorSubType, sub );
				if( not levels.levelValid( s, hw, swLevel ) )
					continue;
				combos = MachPhysLegalWeaponCombos::instance().legalWeaponCombos( s, hw );
			}
			for( size_t c = 0; c != combos.size(); ++c )
			{
				LeanCandidate candidate;
				candidate.type_ = type;
				candidate.subType_ = sub;
				candidate.hwLevel_ = hw;
				candidate.swLevel_ = swLevel;
				candidate.combo_ = combos[ c ];
				pOut->push_back( candidate );
			}
		}
}

static bool kindOfCandidate( const LeanCandidate& c, MachLogAIKind* pKind )
{
	MachLogProductionUnit unit( c.type_, c.subType_, c.hwLevel_, c.swLevel_, 0 );
	unit.weaponCombo( c.combo_ );
	return MachLogAIMatchups::kindOf( unit, pKind );
}

void MachLogAIBrain::leanMachineRequest( int squadIndex, size_t slot, MachLogProductionUnit* pProd )
{
	PRE( pProd != NULL );
	const MachLogAIDifficultyData::TierParams& p = params();
	if( p.counterLean_ <= 0.0 or target_ >= MachPhys::N_RACES )
		return;
	if( pProd->type() != MachLog::AGGRESSOR and pProd->type() != MachLog::ADMINISTRATOR )
		return;
	const MachPhys::Race myRace = pController_->race();
	MachLogRaces::Squadrons& squadrons = MachLogRaces::instance().squadrons( myRace );
	if( squadIndex < 0 or squadIndex >= _STATIC_CAST( int, squadrons.size() ) or attackOperationOf( *squadrons[ squadIndex ] ) == NULL )
		return;
	const MachLogAIIntel::RaceIntel& ti = intel_.race( target_ );
	if( ti.countsOnly_ or ti.composition_.empty() )
		return;

	// One decision per request: the same squad at the same machine count asks for the same thing.
	LeanMemo* pMemo = NULL;
	for( size_t i = 0; i != leanMemo_.size(); ++i )
		if( leanMemo_[ i ].squad_ == squadIndex )
			pMemo = &leanMemo_[ i ];
	if( pMemo != NULL and pMemo->slot_ == slot )
	{
		if( pMemo->leaned_ )
		{
			pProd->type( pMemo->type_ );
			pProd->subType( pMemo->subType_ );
			pProd->hwLevel( pMemo->hwLevel_ );
			pProd->swLevel( pMemo->swLevel_ );
			pProd->weaponCombo( pMemo->combo_ );
		}
		return;
	}
	if( pMemo == NULL )
	{
		LeanMemo memo;
		memo.squad_ = squadIndex;
		leanMemo_.push_back( memo );
		pMemo = &leanMemo_.back();
	}
	pMemo->slot_ = slot;
	pMemo->leaned_ = false;
	++leanRequests_;

	MachLogAIKind requested;
	if( not MachLogAIMatchups::kindOf( *pProd, &requested ) )
		return;
	const double requestedScore = counterScore( requested, ti.composition_ );

	// The squad's other missing machines, then the other makes of this type.
	ctl_vector< LeanCandidate > candidates;
	{
		ctl_vector< MachLogProductionUnit > missing;
		squadrons[ squadIndex ]->missingMachines( &missing );
		for( size_t i = 0; i != missing.size(); ++i )
		{
			const MachLogProductionUnit& m = missing[ i ];
			if( m.type() != MachLog::AGGRESSOR and m.type() != MachLog::ADMINISTRATOR )
				continue;
			LeanCandidate c;
			c.type_ = m.type();
			c.subType_ = m.subType();
			c.hwLevel_ = m.hwLevel();
			c.swLevel_ = m.swLevel();
			c.combo_ = m.weaponCombo();
			candidates.push_back( c );
		}
	}
	sameTypeVariants( pProd->type(), pProd->swLevel(), &candidates );

	const LeanCandidate* pBest = NULL;
	double bestScore = requestedScore;
	MachLogAIKind bestKind = requested;
	for( size_t i = 0; i != candidates.size(); ++i )
	{
		const LeanCandidate& c = candidates[ i ];
		MachLogAIKind kind;
		if( not kindOfCandidate( c, &kind ) or kind == requested or not someFactoryCanBuild( myRace, c ) )
			continue;
		const double score = counterScore( kind, ti.composition_ );
		if( score > bestScore )
		{
			bestScore = score;
			pBest = &c;
			bestKind = kind;
		}
	}
	if( pBest == NULL )
		return;
	// Keep the script's mix: at most COUNTER_LEAN of the requests are swapped.
	if( leaned_ + 1 > p.counterLean_ * leanRequests_ )
		return;

	++leaned_;
	pMemo->leaned_ = true;
	pMemo->type_ = pBest->type_;
	pMemo->subType_ = pBest->subType_;
	pMemo->hwLevel_ = pBest->hwLevel_;
	pMemo->swLevel_ = pBest->swLevel_;
	pMemo->combo_ = pBest->combo_;
	if( MachLogAITelemetry::enabled() )
		decide( "production", format( "counter-lean, squad %d: %s instead of %s (advantage vs %s's army + defences %.2f > %.2f); %d of %d requests swapped, cap %.0f%%",
			squadIndex, MachLogAIMatchups::kindName( bestKind ).c_str(), MachLogAIMatchups::kindName( requested ).c_str(),
			MachLogAITelemetry::raceName( target_ ), bestScore, requestedScore, leaned_, leanRequests_, p.counterLean_ * 100.0 ) );
	pProd->type( pBest->type_ );
	pProd->subType( pBest->subType_ );
	pProd->hwLevel( pBest->hwLevel_ );
	pProd->swLevel( pBest->swLevel_ );
	pProd->weaponCombo( pBest->combo_ );
}

/* //////////////////////////////////////////////////////////////// */

bool MachLogAIBrain::economyRunningNow() const
{
	return MachLogRaces::instance().score( pController_->race() ).BMUsMined() > 0;
}

bool MachLogAIBrain::economyHold() const
{
	// The live bank, not the last tick's: the factory asks every few seconds.
	return state_ == RECOVER or ( not economyRunningNow()
		and MachLogRaces::instance().nBuildingMaterialUnits( pController_->race() ) <= params().economyReserve_ );
}

bool MachLogAIBrain::economyProtected() const
{
	return state_ == RECOVER or not economyRunningNow();
}

bool MachLogAIBrain::isEconomyMachine( MachLog::ObjectType type ) const
{
	return type == MachLog::GEO_LOCATOR or type == MachLog::RESOURCE_CARRIER
		or ( type == MachLog::CONSTRUCTOR
			and MachLogRaces::instance().constructors( pController_->race() ).size() < economyConstructors );
}

//static
bool MachLogAIBrain::isEconomyConstruction( MachLog::ObjectType type )
{
	return type == MachLog::MINE or type == MachLog::SMELTER;
}

bool MachLogAIBrain::holdsProduction( MachLog::ObjectType type ) const
{
	return economyHold() and not isEconomyMachine( type );
}

bool MachLogAIBrain::holdsResearch() const
{
	return economyHold();
}

bool MachLogAIBrain::grantsEconomyStipend( MachLog::ObjectType type ) const
{
	return state_ == RECOVER and params().recoverStipend_
		and ( isEconomyConstruction( type ) or isEconomyMachine( type ) );
}

bool MachLogAIBrain::constructionAffordable( const MachLogProductionUnit& unit )
{
	if( isEconomyConstruction( unit.type() ) or not economyProtected() )
		return true;

	const MachPhys::Race myRace = pController_->race();
	const MachPhys::BuildingMaterialUnits bank = MachLogRaces::instance().nBuildingMaterialUnits( myRace );
	const MachPhys::BuildingMaterialUnits cost = constructionCost( unit );
	const MachPhys::BuildingMaterialUnits reserve = params().economyReserve_;
	const MachPhys::BuildingMaterialUnits committed = unpaidConstructionCost( myRace );
	if( bank >= cost + reserve + committed )
		return true;

	const PhysAbsoluteTime timeNow = SimManager::instance().currentTime();
	if( timeNow >= nextDeferReportTime_ )
	{
		nextDeferReportTime_ = timeNow + deferReportInterval;
		if( MachLogAITelemetry::enabled() )
			decideAt( "construction", format( "deferring %s: bank %d, needs %d + reserve %d + committed %d (%s)",
				constructionTypeName( unit.type() ), _STATIC_CAST( int, bank ), _STATIC_CAST( int, cost ), _STATIC_CAST( int, reserve ),
				_STATIC_CAST( int, committed ), state_ == RECOVER ? "rebuilding income" : "no ore delivered yet" ),
				unit.globalTransform().position() );
	}
	return false;
}

bool MachLogAIBrain::attackGateOpen() const
{
	// Open only for the wave's window: later machines mass at home for the next wave while
	// the squads already on the rampage fight on.
	return windowOpen();
}

PhysRelativeTime MachLogAIBrain::timeWithoutWave() const
{
	return SimManager::instance().currentTime() - noWaveSince_;
}

bool MachLogAIBrain::keptHomeInForcedWave( int squadIndex, const MachLogSquadron& squad ) const
{
	const MachLogTaskAttackOperation* pOp = attackOperationOf( squad );
	if( pOp == NULL )
		return true;
	const int minimum = pOp->nMinimumMachines() > 1 ? pOp->nMinimumMachines() : 1;
	if( _STATIC_CAST( int, squad.machines().size() ) >= minimum )
		return false;
	for( size_t i = 0; i != focus_.size(); ++i )
		if( focus_[ i ] == squadIndex )
			return true;
	return false;
}

bool MachLogAIBrain::squadJoinsForcedWave( const MachLogSquadron& squad ) const
{
	if( not forcedWave_ or not windowOpen() or squad.machines().size() == 0 )
		return false;
	const MachLogRaces::Squadrons& squadrons = MachLogRaces::instance().squadrons( pController_->race() );
	for( size_t i = 0; i != squadrons.size(); ++i )
		if( squadrons[ i ] == &squad )
			return not keptHomeInForcedWave( _STATIC_CAST( int, i ), squad );
	return false;
}

void MachLogAIBrain::assessForcedWave()
{
	// Machines at home and not on the rampage in attack squads below their MINIMUM (the ready
	// sensor already counts the squads at their minimum): those a forced wave adds, and those
	// it keeps home because production is filling their squad now.
	forcedExtra_ = keptHome_ = 0;
	forceCandidates_.erase( forceCandidates_.begin(), forceCandidates_.end() );
	const MachLogAISensorReader::MachineList& ready = reader_.readyMachines();
	for( size_t i = 0; i != ready.size(); ++i )
		forceCandidates_.push_back( ready[ i ] );
	const MachLogRaces& races = MachLogRaces::instance();
	const MachPhys::Race myRace = pController_->race();
	if( races.pods( myRace ).size() > 0 )
	{
		const MexPoint3d& podPosition = races.pods( myRace ).front()->position();
		const MATHEX_SCALAR sqrHomeRadius = params().homeRadius_ * params().homeRadius_;
		const MachLogRaces::Squadrons& squadrons = races.squadrons( myRace );
		for( size_t i = 0; i != squadrons.size(); ++i )
		{
			const MachLogSquadron& squad = *squadrons[ i ];
			const MachLogTaskAttackOperation* pOp = attackOperationOf( squad );
			if( pOp == NULL or pOp->initialDelayPending() or pOp->isRampaging() )
				continue;
			const int minimum = pOp->nMinimumMachines() > 1 ? pOp->nMinimumMachines() : 1;
			if( _STATIC_CAST( int, squad.machines().size() ) >= minimum )
				continue;
			const bool kept = keptHomeInForcedWave( _STATIC_CAST( int, i ), squad );
			int n = 0;
			for( MachLogSquadron::Machines::const_iterator m = squad.machines().begin(); m != squad.machines().end(); ++m )
				if( isFightingMachine( **m ) and not (*m)->rampaging()
					and (*m)->position().sqrEuclidianDistance( podPosition ) <= sqrHomeRadius )
				{
					++n;
					if( not kept )
						forceCandidates_.push_back( *m );
				}
			if( kept )
				keptHome_ += n;
			else
				forcedExtra_ += n;
		}
	}
	forcible_ = sensors_.ready_ + forcedExtra_;
	chooseHomeGuard();
}

// A forced wave's home guard candidate, ranked for defence.
struct MachLogAIGuardCandidate
{
	const MachLogMachine*	pMachine_;
	unsigned long			id_;
	MachLogAIKind			kind_;
	bool					hasKind_;
	double					score_;		// strength-weighted mean exchange ratio against the threat
	double					effective_;	// strength x matchup advantage against the threat
};

static bool betterDefender( const MachLogAIGuardCandidate& a, const MachLogAIGuardCandidate& b )
{
	if( a.score_ != b.score_ )
		return a.score_ > b.score_;
	return a.id_ < b.id_;
}

void MachLogAIBrain::chooseHomeGuard()
{
	const MachLogAIDifficultyData::TierParams& p = params();
	guardPick_.erase( guardPick_.begin(), guardPick_.end() );
	guard_ = 0;
	guardWhy_ = "no home guard (FORCED_HOME_GUARD 0 0 0)";
	const int n = _STATIC_CAST( int, forceCandidates_.size() );
	if( p.attackTimeout_ <= 0.0 or n == 0
		or ( p.forcedGuardFraction_ <= 0.0 and p.forcedGuardMin_ <= 0 and p.forcedGuardThreat_ <= 0.0 ) )
		return;

	// The threat: the largest hostile army this tier's intel knows of (it can come for the base
	// while the wave is out), by kind, without its turrets (they stay at home).
	MachLogAIMatchups& matchups = MachLogAIMatchups::instance();
	MachPhys::Race threatRace = MachPhys::N_RACES;
	double threatStrength = 0.0;
	for( MachPhys::Race r = MachPhys::RED; r < MachPhys::N_RACES; r = static_cast< MachPhys::Race >( r + 1 ) )
	{
		const MachLogAIIntel::RaceIntel& ti = intel_.race( r );
		if( not ti.hostile_ or not ti.known_ or not ti.alive_ )
			continue;
		const double strength = ti.countsOnly_ ? ti.armyCount_ * unitStrength_ : ti.armyStrength_;
		if( strength > threatStrength )
		{
			threatStrength = strength;
			threatRace = r;
		}
	}
	MachLogAIIntel::Composition threat;
	if( threatRace < MachPhys::N_RACES and not intel_.race( threatRace ).countsOnly_ )
	{
		const MachLogAIIntel::Composition& all = intel_.race( threatRace ).composition_;
		for( size_t i = 0; i != all.size(); ++i )
			if( not matchups.profile( all[ i ].kind_ ).static_ )
				threat.push_back( all[ i ] );
	}

	// Best defenders first: the highest mean exchange ratio against that army (ties: oldest).
	ctl_vector< MachLogAIGuardCandidate > candidates;
	candidates.reserve( n );
	for( int i = 0; i != n; ++i )
	{
		const MachLogMachine& machine = *forceCandidates_[ i ];
		MachLogAIGuardCandidate c;
		c.pMachine_ = &machine;
		c.id_ = _STATIC_CAST( unsigned long, machine.id() );
		c.hasKind_ = MachLogAIMatchups::kindOf( machine, &c.kind_ );
		c.score_ = 1.0;
		const double strength = machine.militaryStrength();
		c.effective_ = strength;
		if( c.hasKind_ and not threat.empty() )
		{
			double sum = 0.0;
			double weight = 0.0;
			for( size_t t = 0; t != threat.size(); ++t )
			{
				sum += threat[ t ].strength_ * matchups.score( c.kind_, threat[ t ].kind_ );
				weight += threat[ t ].strength_;
			}
			if( weight > 0.0 )
				c.score_ = sum / weight;
			MachLogAIIntel::Composition one;
			MachLogAIIntel::add( &one, machine );
			c.effective_ = strength * MachLogAIIntel::advantage( one, threat );
		}
		candidates.push_back( c );
	}
	std::sort( candidates.begin(), candidates.end(), betterDefender );

	// How many: the most of the minimum, the share and what the threat needs, but WAVE_MIN
	// must still go (the minimum is kept anyway: the forced wave waits for it).
	const int minimum = p.forcedGuardMin_ < n ? p.forcedGuardMin_ : n;
	const int byFraction = _STATIC_CAST( int, p.forcedGuardFraction_ * n + 0.5 );
	const double need = p.forcedGuardThreat_ * threatStrength;
	int byThreat = 0;
	double have = 0.0;
	while( need > 0.0 and have < need and byThreat < n )
		have += candidates[ byThreat++ ].effective_;
	// The minimum and what the threat needs stay home whatever happens (the forced wave waits
	// until WAVE_MIN can go besides them); the share never cuts the wave below WAVE_MIN.
	const int required = minimum > byThreat ? minimum : byThreat;
	const int shareCap = n - p.waveMin_;
	const int share = byFraction < shareCap ? byFraction : shareCap;
	const int wanted = byFraction > required ? byFraction : required;
	guard_ = share > required ? share : required;
	for( int i = 0; i != guard_; ++i )
		guardPick_.push_back( candidates[ i ].pMachine_ );

	string threatText = "no hostile army known";
	if( threatRace < MachPhys::N_RACES )
		threatText = format( "%s army %.0f x %.2f = %.0f needs %d (%.0f)", MachLogAITelemetry::raceName( threatRace ),
			threatStrength, p.forcedGuardThreat_, need, byThreat, have );
	guardWhy_ = format( "home guard %d of %d kept (most of: minimum %d, %.0f%% = %d, threat %s%s)", guard_, n, minimum,
		100.0 * p.forcedGuardFraction_, byFraction, threatText.c_str(),
		wanted > guard_ ? format( "; share capped so that %d go", n - guard_ ).c_str() : "" );
	if( guard_ > 0 )
	{
		// The kinds kept, best defender first, with their exchange ratio against the threat.
		guardWhy_ += ":";
		for( int i = 0; i != guard_; )
		{
			int same = 1;
			while( i + same != guard_ and candidates[ i + same ].hasKind_ and candidates[ i ].hasKind_
				and candidates[ i + same ].kind_ == candidates[ i ].kind_ )
				++same;
			guardWhy_ += format( "%s %dx %s (score %.2f)", i == 0 ? "" : ",", same,
				candidates[ i ].hasKind_ ? MachLogAIMatchups::kindName( candidates[ i ].kind_ ).c_str() : "machine",
				candidates[ i ].score_ );
			i += same;
		}
	}
}

bool MachLogAIBrain::isHomeGuard( const MachLogMachine& machine ) const
{
	if( not forcedWave_ or not windowOpen() or guardIds_.empty() )
		return false;
	const unsigned long id = _STATIC_CAST( unsigned long, machine.id() );
	for( size_t i = 0; i != guardIds_.size(); ++i )
		if( guardIds_[ i ] == id )
			return true;
	return false;
}

bool MachLogAIBrain::squadHeldAsHomeGuard( const MachLogSquadron& squad ) const
{
	if( not forcedWave_ or not windowOpen() or guardIds_.empty() or squad.machines().size() == 0 )
		return false;
	for( MachLogSquadron::Machines::const_iterator m = squad.machines().begin(); m != squad.machines().end(); ++m )
		if( not isHomeGuard( **m ) )
			return false;
	return true;
}

bool MachLogAIBrain::mineRequestsUrgent() const
{
	return state_ == RECOVER;
}

void MachLogAIBrain::noteEnemyContact()
{
	reader_.noteEnemyContact();
}

void MachLogAIBrain::noteMineQueued( bool urgent, const MexPoint3d& position )
{
	if( MachLogAITelemetry::enabled() )
		decideAt( "mine", format( "queued %s mine request at the nearest surveyed site (%d mines built)",
			urgent ? "a priority" : "a", sensors_.mines_ ), position );
}

MachLogAIBrain::State MachLogAIBrain::state() const
{
	return state_;
}

const string& MachLogAIBrain::goal() const
{
	return goal_;
}

const MachLogAISensors& MachLogAIBrain::sensors() const
{
	return sensors_;
}

string MachLogAIBrain::overlayLine() const
{
	return format( "%s %s %s %s  ready %d/%d  army %d  bmu %d  | %s",
		MachLogAITelemetry::raceName( pController_->race() ), MachLogAIDifficultyData::tierName( difficulty_ ),
		stateId( state_ ), clockText( timeInState() ).c_str(), sensors_.ready_, sensors_.waveTarget_, sensors_.army_,
		sensors_.bmu_, goal_.c_str() );
}

/* //////////////////////////////////////////////////////////////// */

bool MachLogAIBrain::threatHigh( const MachLogAIBrain& b, string* pWhy )
{
	if( b.sensors_.threat_ < b.params().defendThreat_ )
		return false;
	*pWhy = format( "%d enemies within %.0fm of the pod >= %d", b.sensors_.threat_, b.params().defendRadius_, b.params().defendThreat_ );
	return true;
}

bool MachLogAIBrain::threatVeryHigh( const MachLogAIBrain& b, string* pWhy )
{
	if( b.sensors_.threat_ < 2 * b.params().defendThreat_ )
		return false;
	*pWhy = format( "%d enemies within %.0fm of the pod >= 2 x %d", b.sensors_.threat_, b.params().defendRadius_, b.params().defendThreat_ );
	return true;
}

bool MachLogAIBrain::incomeUp( const MachLogAIBrain& b, string* pWhy )
{
	const MachLogAIDifficultyData::TierParams& p = b.params();
	if( b.sensors_.mines_ < p.bootstrapMines_ or b.sensors_.carriers_ < p.bootstrapCarriers_ )
		return false;
	*pWhy = format( "%d mines complete >= %d and %d carriers >= %d", b.sensors_.mines_, p.bootstrapMines_, b.sensors_.carriers_, p.bootstrapCarriers_ );
	return true;
}

bool MachLogAIBrain::bootstrapTimedOut( const MachLogAIBrain& b, string* pWhy )
{
	const MachLogAIDifficultyData::TierParams& p = b.params();
	if( b.timeInState() < p.bootstrapTimeout_ )
		return false;
	*pWhy = format( "%.0fs in BOOTSTRAP >= %.0fs with %d/%d mines and %d/%d carriers", b.timeInState(), p.bootstrapTimeout_,
		b.sensors_.mines_, p.bootstrapMines_, b.sensors_.carriers_, p.bootstrapCarriers_ );
	return true;
}

bool MachLogAIBrain::economyCollapsed( const MachLogAIBrain& b, string* pWhy )
{
	if( b.collapseSince_ < 0.0 )
		return false;
	const PhysRelativeTime held = SimManager::instance().currentTime() - b.collapseSince_;
	if( held < collapseHoldTime )
		return false;
	*pWhy = format( "bank %d < %d, income 0 with %d mines complete (%d building) and %d carriers for %.0fs", b.sensors_.bmu_,
		b.params().recoverBank_, b.sensors_.mines_, b.sensors_.minesBuilding_, b.sensors_.carriers_, held );
	return true;
}

bool MachLogAIBrain::waveReady( const MachLogAIBrain& b, string* pWhy )
{
	if( b.sensors_.ready_ < b.sensors_.waveTarget_ or b.tooEarlyToAttack() or not b.attackOk_ )
		return false;
	*pWhy = format( "%d machines ready in %d squads >= wave target %d; %s", b.sensors_.ready_, b.sensors_.readySquads_,
		b.sensors_.waveTarget_, b.attackWhy_.c_str() );
	return true;
}

bool MachLogAIBrain::buildUpTimedOut( const MachLogAIBrain& b, string* pWhy )
{
	const MachLogAIDifficultyData::TierParams& p = b.params();
	if( b.timeInState() < p.buildUpTimeout_ or b.sensors_.ready_ < p.waveMin_ or b.tooEarlyToAttack() or not b.attackOk_ )
		return false;
	*pWhy = format( "%.0fs in BUILD_UP >= %.0fs and %d machines ready >= %d (wave target %d); %s", b.timeInState(),
		p.buildUpTimeout_, b.sensors_.ready_, p.waveMin_, b.sensors_.waveTarget_, b.attackWhy_.c_str() );
	return true;
}

bool MachLogAIBrain::forcedAttack( const MachLogAIBrain& b, string* pWhy )
{
	const MachLogAIDifficultyData::TierParams& p = b.params();
	if( p.attackTimeout_ <= 0.0 or b.timeWithoutWave() < p.attackTimeout_ or b.tooEarlyToAttack()
		or b.forcible_ - b.guard_ < p.waveMin_ )
		return false;
	*pWhy = format( "%.0fs without a wave >= ATTACK_TIMEOUT %.0fs: %d machines go (%d ready + %d from squads below their minimum, "
		"less the guard), %s; %d kept home in squads being filled; advantage check skipped (%s: %s)", b.timeWithoutWave(), p.attackTimeout_,
		b.forcible_ - b.guard_, b.sensors_.ready_, b.forcedExtra_, b.guardWhy_.c_str(), b.keptHome_, b.attackOk_ ? "it passes" : "it would hold",
		b.attackWhy_.c_str() );
	return true;
}

bool MachLogAIBrain::waveLosing( const MachLogAIBrain& b, string* pWhy )
{
	if( not b.losing_ )
		return false;
	*pWhy = b.losingWhy_;
	return true;
}

bool MachLogAIBrain::waveSpent( const MachLogAIBrain& b, string* pWhy )
{
	if( b.windowOpen() or b.timeInState() < spentNotBefore )
		return false;
	const double floorOut = b.launched_ * b.params().regroupFraction_;
	if( b.sensors_.armyOut_ > floorOut )
		return false;
	*pWhy = format( "%d machines out <= %d launched x %.2f after %.0fs", b.sensors_.armyOut_, b.launched_, b.params().regroupFraction_,
		b.timeInState() );
	return true;
}

bool MachLogAIBrain::nextWaveReady( const MachLogAIBrain& b, string* pWhy )
{
	if( b.windowOpen() or b.sensors_.ready_ < b.sensors_.waveTarget_ )
		return false;
	*pWhy = format( "%d machines ready at home >= next wave target %d, %d still out", b.sensors_.ready_,
		b.sensors_.waveTarget_, b.sensors_.armyOut_ );
	return true;
}

bool MachLogAIBrain::assaultTimedOut( const MachLogAIBrain& b, string* pWhy )
{
	if( b.windowOpen() or b.timeInState() < b.params().assaultMaxTime_ )
		return false;
	*pWhy = format( "%.0fs in ASSAULT >= %.0fs, %d machines out of %d launched", b.timeInState(), b.params().assaultMaxTime_,
		b.sensors_.armyOut_, b.launched_ );
	return true;
}

bool MachLogAIBrain::threatCleared( string* pWhy ) const
{
	if( threatClearSince_ < 0.0 )
		return false;
	const PhysRelativeTime clear = SimManager::instance().currentTime() - threatClearSince_;
	if( clear < params().defendClearTime_ )
		return false;
	*pWhy = format( "no enemies near the pod for %.0fs >= %.0fs, back to %s", clear, params().defendClearTime_, stateId( returnState_ ) );
	return true;
}

bool MachLogAIBrain::clearToBootstrap( const MachLogAIBrain& b, string* pWhy )
{
	return b.returnState_ == BOOTSTRAP and b.threatCleared( pWhy );
}

bool MachLogAIBrain::clearToBuildUp( const MachLogAIBrain& b, string* pWhy )
{
	return b.returnState_ == BUILD_UP and b.threatCleared( pWhy );
}

bool MachLogAIBrain::clearToAssault( const MachLogAIBrain& b, string* pWhy )
{
	return b.returnState_ == ASSAULT and b.threatCleared( pWhy );
}

bool MachLogAIBrain::incomeRestored( const MachLogAIBrain& b, string* pWhy )
{
	if( b.sensors_.mines_ < 1 or b.sensors_.carriers_ < 1 or b.sensors_.income_ <= 0.0 )
		return false;
	*pWhy = format( "%d mines complete >= 1, %d carriers >= 1 and income %.0f > 0", b.sensors_.mines_, b.sensors_.carriers_,
		b.sensors_.income_ );
	return true;
}

/* //////////////////////////////////////////////////////////////// */

//static
const MachLogAIBrain::StateDef& MachLogAIBrain::stateDef( State state )
{
	PRE( state < N_STATES );
	return states_[ state ];
}

//static
size_t MachLogAIBrain::nTransitions()
{
	return sizeof( transitions_ ) / sizeof( transitions_[ 0 ] );
}

//static
const MachLogAIBrain::TransitionDef& MachLogAIBrain::transitionDef( size_t index )
{
	PRE( index < nTransitions() );
	return transitions_[ index ];
}

//static
const char* MachLogAIBrain::stateId( State state )
{
	return stateDef( state ).id_;
}

//static
const MachLogAIBrain::StateDef& MachLogAIBrain::originalStateDef()
{
	static const StateDef original = { N_STATES, "ORIGINAL", "Original AI", "The original game's AI: no commander" };
	return original;
}

//static
string MachLogAIBrain::devOverlayText()
{
	const MachLogRaces& races = MachLogRaces::instance();
	string text;
	for( MachPhys::Race r = MachPhys::RED; r < MachPhys::N_RACES; r = static_cast< MachPhys::Race >( r + 1 ) )
	{
		if( not races.raceInGame( r ) or races.controller( r ).type() != MachLogController::AI_CONTROLLER )
			continue;
		const MachLogAIController& controller = races.AIController( r );
		if( controller.brain() != NULL )
			text += controller.brain()->overlayLine();
		else
			text += format( "%s ORIGINAL", MachLogAITelemetry::raceName( r ) );
		text += "\n";
	}
	return text;
}

/* End AIBRAIN.CPP **************************************************/

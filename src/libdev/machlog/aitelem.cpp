/*
 * A I T E L E M . C P P
 * (c) Charybdis Limited, 1998. All Rights Reserved
 */

#include "machlog/aitelem.hpp"

#include <cstdlib>
#include <cstring>
#include <cmath>
#include <iostream>

#include "ctl/list.hpp"

#include "mathex/point3d.hpp"

#include "sim/manager.hpp"

#include "machphys/plansurf.hpp"

#include "machphys/objdata.hpp"
#include "machlog/actor.hpp"
#include "machlog/aibrain.hpp"
#include "machlog/aidifdat.hpp"
#include "machlog/cntrl_ai.hpp"
#include "machlog/constron.hpp"
#include "machlog/planet.hpp"
#include "machlog/pod.hpp"
#include "machlog/races.hpp"

/* //////////////////////////////////////////////////////////////// */

static string jsonString( const string& text )
{
	string result( "\"" );
	for( size_t i = 0; i != text.length(); ++i )
	{
		const unsigned char c = _STATIC_CAST( unsigned char, text[ i ] );
		switch( c )
		{
			case '"':  result += "\\\""; break;
			case '\\': result += "\\\\"; break;
			case '\n': result += "\\n"; break;
			case '\r': result += "\\r"; break;
			case '\t': result += "\\t"; break;
			default:
				if( c < 0x20 or c == 0x7f )
				{
					char buffer[ 8 ];
					snprintf( buffer, sizeof( buffer ), "\\u%04x", c );
					result += buffer;
				}
				else
					result += _STATIC_CAST( char, c );
				break;
		}
	}
	result += "\"";
	return result;
}

static string jsonNumber( double value, const char* pFormat = "%.2f" )
{
	if( not std::isfinite( value ) )
		value = 0.0;
	char buffer[ 40 ];
	snprintf( buffer, sizeof( buffer ), pFormat, value );
	return buffer;
}

static string jsonInt( long value )
{
	char buffer[ 24 ];
	snprintf( buffer, sizeof( buffer ), "%ld", value );
	return buffer;
}

static string jsonBool( bool value )
{
	return value ? "true" : "false";
}

static string pair( const char* key, const string& jsonValue )
{
	return jsonString( key ) + ":" + jsonValue;
}

// Strip any directory and extension: "data/m_desert.scn" -> "m_desert".
static string baseName( const string& path )
{
	size_t start = path.find_last_of( "/\\" );
	start = ( start == string::npos ) ? 0 : start + 1;
	size_t end = path.find_last_of( '.' );
	if( end == string::npos or end < start )
		end = path.length();
	return path.substr( start, end - start );
}

static char machineKind( MachLog::ObjectType type )
{
	switch( type )
	{
		case MachLog::AGGRESSOR:        return 'A';
		case MachLog::ADMINISTRATOR:    return 'D';
		case MachLog::CONSTRUCTOR:      return 'C';
		case MachLog::RESOURCE_CARRIER: return 'R';
		case MachLog::GEO_LOCATOR:      return 'L';
		case MachLog::SPY_LOCATOR:      return 'S';
		case MachLog::TECHNICIAN:       return 'T';
		case MachLog::APC:              return 'P';
		default:                        return 0;
	}
}

static char constructionKind( MachLog::ObjectType type )
{
	switch( type )
	{
		case MachLog::POD:                 return 'P';
		case MachLog::FACTORY:             return 'F';
		case MachLog::MINE:                return 'M';
		case MachLog::SMELTER:             return 'S';
		case MachLog::HARDWARE_LAB:        return 'H';
		case MachLog::MISSILE_EMPLACEMENT: return 'E';
		case MachLog::GARRISON:            return 'G';
		case MachLog::BEACON:              return 'B';
		default:                           return 0;
	}
}

/* //////////////////////////////////////////////////////////////// */

//static
MachLogAITelemetry& MachLogAITelemetry::instance()
{
	static MachLogAITelemetry instance_;
	return instance_;
}

//static
bool MachLogAITelemetry::devMode()
{
	static const bool dev = getenv( "MACH_DEV" ) != NULL and strcmp( getenv( "MACH_DEV" ), "1" ) == 0;
	return dev;
}

//static
bool MachLogAITelemetry::enabled()
{
	static const bool on = ( getenv( "MACH_AI_LOG" ) != NULL and *getenv( "MACH_AI_LOG" ) != '\0' ) or devMode();
	return on;
}

MachLogAITelemetry::MachLogAITelemetry()
:	pFile_( NULL ),
	matchOpen_( false ),
	matchStartTime_( 0.0 ),
	nextSnapshotTime_( 0.0 ),
	snapshotInterval_( 5.0 )
{
	for( size_t i = 0; i != MachPhys::N_RACES; ++i )
	{
		raceIndex_[ i ] = -1;
		pOriginalReaders_[ i ] = NULL;
	}
	resetKills();

	const char* pLog = getenv( "MACH_AI_LOG" );
	if( pLog != NULL and *pLog != '\0' )
		path_ = pLog;
	else if( devMode() )
	{
		const char* pStateDir = getenv( "MACH_STATE_DIR" );
		if( pStateDir != NULL and *pStateDir != '\0' )
		{
			path_ = pStateDir;
			if( path_[ path_.length() - 1 ] != '/' )
				path_ += "/";
		}
		path_ += "ai-log.jsonl";
	}

	const char* pSecs = getenv( "MACH_AI_SNAPSHOT_SECS" );
	if( pSecs != NULL and atof( pSecs ) > 0.0 )
		snapshotInterval_ = atof( pSecs );
}

MachLogAITelemetry::~MachLogAITelemetry()
{
	if( pFile_ != NULL )
		fclose( pFile_ );
	for( size_t i = 0; i != MachPhys::N_RACES; ++i )
		_DELETE( pOriginalReaders_[ i ] );
}

//static
const char* MachLogAITelemetry::raceName( MachPhys::Race race )
{
	switch( race )
	{
		case MachPhys::RED:    return "RED";
		case MachPhys::BLUE:   return "BLUE";
		case MachPhys::GREEN:  return "GREEN";
		case MachPhys::YELLOW: return "YELLOW";
		default:               return "NORACE";
	}
}

//static
const char* MachLogAITelemetry::defConName( MachLog::DefCon defCon )
{
	switch( defCon )
	{
		case MachLog::DEFCON_HIGH:   return "HIGH";
		case MachLog::DEFCON_NORMAL: return "NORMAL";
		default:                     return "LOW";
	}
}

bool MachLogAITelemetry::matchOpen() const
{
	return matchOpen_;
}

string MachLogAITelemetry::timeText() const
{
	return jsonNumber( SimManager::instance().currentTime(), "%.3f" );
}

void MachLogAITelemetry::writeLine( const string& line )
{
	if( pFile_ == NULL or not matchOpen_ )
		return;
	fputs( line.c_str(), pFile_ );
	fputc( '\n', pFile_ );
	fflush( pFile_ );
}

/* //////////////////////////////////////////////////////////////// */

void MachLogAITelemetry::beginMatch( const string& scenarioName, const string& planetName )
{
	if( not enabled() )
		return;

	if( pFile_ != NULL )
		fclose( pFile_ );
	pFile_ = fopen( path_.c_str(), "w" );
	if( pFile_ == NULL )
	{
		std::cerr << "MACH_AI_LOG: cannot write " << path_ << std::endl;
		matchOpen_ = false;
		return;
	}

	for( size_t i = 0; i != MachPhys::N_RACES; ++i )
	{
		_DELETE( pOriginalReaders_[ i ] );
		pOriginalReaders_[ i ] = NULL;
	}

	resetKills();
	matchOpen_ = true;
	matchStartTime_ = SimManager::instance().currentTime();
	nextSnapshotTime_ = matchStartTime_;
	writeMeta( scenarioName, planetName );
}

void MachLogAITelemetry::endMatch( const char* reason )
{
	if( not enabled() or not matchOpen_ )
		return;
	writeLine( "{" + pair( "type", jsonString( "end" ) ) + "," + pair( "t", timeText() ) + ","
		+ pair( "reason", jsonString( reason ) ) + "}" );
	matchOpen_ = false;
	if( pFile_ != NULL )
		fclose( pFile_ );
	pFile_ = NULL;
}

void MachLogAITelemetry::writeMeta( const string& scenarioName, const string& planetName )
{
	const MachLogRaces& races = MachLogRaces::instance();

	string line = "{" + pair( "type", jsonString( "meta" ) ) + "," + pair( "version", "1" ) + ","
		+ pair( "scenario", jsonString( baseName( scenarioName ) ) ) + ","
		+ pair( "planet", jsonString( baseName( planetName ) ) ) + ",";

	MATHEX_SCALAR minX = 0, minY = 0, maxX = 1, maxY = 1;
	if( MachLogPlanet::instance().surface() != NULL )
	{
		const MachPhysPlanetSurface& surface = *MachLogPlanet::instance().surface();
		minX = surface.xMin();
		minY = surface.yMin();
		maxX = surface.xMax();
		maxY = surface.yMax();
	}
	line += pair( "world", "{" + pair( "minX", jsonNumber( minX, "%.0f" ) ) + "," + pair( "minY", jsonNumber( minY, "%.0f" ) ) + ","
		+ pair( "maxX", jsonNumber( maxX, "%.0f" ) ) + "," + pair( "maxY", jsonNumber( maxY, "%.0f" ) ) + "}" ) + ",";

	// Every race in the game, in race order; snapshot lines refer to them by this index.
	string raceList;
	int nListed = 0;
	bool anyOriginal = false;
	for( MachPhys::Race r = MachPhys::RED; r < MachPhys::N_RACES; r = static_cast< MachPhys::Race >( r + 1 ) )
	{
		raceIndex_[ r ] = -1;
		if( not races.raceInGame( r ) )
			continue;
		raceIndex_[ r ] = nListed++;
		if( raceList.length() > 0 )
			raceList += ",";
		raceList += "{" + pair( "race", jsonString( raceName( r ) ) ) + ",";
		if( races.controller( r ).type() == MachLogController::AI_CONTROLLER )
		{
			const MachLogAIController& controller = races.AIController( r );
			if( controller.difficulty() == MachLog::AI_DIFFICULTY_ORIGINAL )
				anyOriginal = true;
			raceList += pair( "controller", jsonString( "AI" ) ) + ","
				+ pair( "tier", jsonString( MachLogAIDifficultyData::tierName( controller.difficulty() ) ) ) + ","
				+ pair( "script", jsonString( controller.scriptPath() ) );
		}
		else
			raceList += pair( "controller", jsonString( "PLAYER" ) );
		if( races.pods( r ).size() > 0 )
		{
			const MexPoint3d& pod = races.pods( r ).front()->position();
			raceList += "," + pair( "pod", "[" + jsonNumber( pod.x(), "%.0f" ) + "," + jsonNumber( pod.y(), "%.0f" ) + "]" );
		}
		raceList += "}";
	}
	line += pair( "races", "[" + raceList + "]" ) + ",";

	// The brain's own table, so the viewer's diagram is the code's.
	string states;
	for( size_t s = 0; s != MachLogAIBrain::N_STATES; ++s )
	{
		const MachLogAIBrain::StateDef& def = MachLogAIBrain::stateDef( _STATIC_CAST( MachLogAIBrain::State, s ) );
		if( states.length() > 0 )
			states += ",";
		states += "{" + pair( "id", jsonString( def.id_ ) ) + "," + pair( "label", jsonString( def.label_ ) ) + ","
			+ pair( "goal", jsonString( def.goal_ ) ) + "}";
	}
	if( anyOriginal )
	{
		const MachLogAIBrain::StateDef& def = MachLogAIBrain::originalStateDef();
		states += ",{" + pair( "id", jsonString( def.id_ ) ) + "," + pair( "label", jsonString( def.label_ ) ) + ","
			+ pair( "goal", jsonString( def.goal_ ) ) + "}";
	}
	string transitions;
	for( size_t i = 0; i != MachLogAIBrain::nTransitions(); ++i )
	{
		const MachLogAIBrain::TransitionDef& def = MachLogAIBrain::transitionDef( i );
		if( transitions.length() > 0 )
			transitions += ",";
		transitions += "{" + pair( "from", jsonString( MachLogAIBrain::stateId( def.from_ ) ) ) + ","
			+ pair( "to", jsonString( MachLogAIBrain::stateId( def.to_ ) ) ) + ","
			+ pair( "label", jsonString( def.label_ ) ) + "," + pair( "when", jsonString( def.when_ ) ) + "}";
	}
	line += pair( "fsm", "{" + pair( "states", "[" + states + "]" ) + "," + pair( "transitions", "[" + transitions + "]" ) + "}" ) + ",";

	string params;
	const MachLog::AIDifficulty tiers[] =
		{ MachLog::AI_DIFFICULTY_EASY, MachLog::AI_DIFFICULTY_MEDIUM, MachLog::AI_DIFFICULTY_HARD, MachLog::AI_DIFFICULTY_ORIGINAL };
	for( size_t t = 0; t != 4; ++t )
	{
		MachLogAIDifficultyData::ParamEntries entries;
		MachLogAIDifficultyData::instance().paramEntries( tiers[ t ], &entries );
		string values;
		for( size_t e = 0; e != entries.size(); ++e )
		{
			if( values.length() > 0 )
				values += ",";
			values += pair( entries[ e ].key_.c_str(), entries[ e ].numeric_ ? entries[ e ].value_ : jsonString( entries[ e ].value_ ) );
		}
		if( params.length() > 0 )
			params += ",";
		params += pair( MachLogAIDifficultyData::tierName( tiers[ t ] ), "{" + values + "}" );
	}
	line += pair( "params", "{" + params + "}" ) + "}";

	writeLine( line );
}

/* //////////////////////////////////////////////////////////////// */

void MachLogAITelemetry::tick
(
	MachPhys::Race race, const char* state, PhysAbsoluteTime since, const string& goal,
	const MachLogAISensors& s, bool militaryHold, bool attackGateOpen, MachLog::DefCon defCon
)
{
	if( not enabled() or not matchOpen_ )
		return;

	const string sensors = "{"
		+ pair( "bmu", jsonInt( s.bmu_ ) ) + "," + pair( "income", jsonNumber( s.income_ ) ) + ","
		+ pair( "mines", jsonInt( s.mines_ ) ) + "," + pair( "minesBuilding", jsonInt( s.minesBuilding_ ) ) + ","
		+ pair( "carriers", jsonInt( s.carriers_ ) ) + ","
		+ pair( "surveyed", jsonInt( s.surveyed_ ) ) + "," + pair( "known", jsonInt( s.known_ ) ) + ","
		+ pair( "army", jsonInt( s.army_ ) ) + "," + pair( "armyHome", jsonInt( s.armyHome_ ) ) + ","
		+ pair( "armyOut", jsonInt( s.armyOut_ ) ) + "," + pair( "ready", jsonInt( s.ready_ ) ) + ","
		+ pair( "readySquads", jsonInt( s.readySquads_ ) ) + "," + pair( "waveTarget", jsonInt( s.waveTarget_ ) ) + ","
		// Old name of waveTarget, kept for existing readers.
		+ pair( "armyTarget", jsonInt( s.waveTarget_ ) ) + ","
		+ pair( "enemyArmy", jsonInt( s.enemyArmy_ ) ) + "," + pair( "threat", jsonInt( s.threat_ ) ) + ","
		+ pair( "constructors", jsonInt( s.constructors_ ) ) + "," + pair( "factories", jsonInt( s.factories_ ) ) + ","
		+ pair( "constructions", jsonInt( s.constructions_ ) ) + "," + pair( "score", jsonInt( s.score_ ) ) + ","
		+ pair( "milBuilt", jsonInt( s.milBuilt_ ) ) + "," + pair( "kills", jsonInt( s.kills_ ) ) + ","
		+ pair( "losses", jsonInt( s.losses_ ) ) + ","
		// Fighting smart: strengths are MachActor::militaryStrength sums.
		+ pair( "armyStr", jsonNumber( s.armyStrength_ ) ) + "," + pair( "readyStr", jsonNumber( s.readyStrength_ ) ) + ","
		+ pair( "outStr", jsonNumber( s.outStrength_ ) ) + "," + pair( "nearEnemyStr", jsonNumber( s.nearEnemyStrength_ ) ) + ","
		+ pair( "target", jsonInt( s.target_ ) ) + "," + pair( "targetStr", jsonNumber( s.targetStrength_ ) ) + ","
		+ pair( "targetHome", jsonNumber( s.targetHome_ ) ) + "," + pair( "targetDefence", jsonNumber( s.targetDefence_ ) ) + ","
		+ pair( "advantage", jsonNumber( s.advantage_ ) )
		+ killSensors( race ) + "}";
	const string flags = "{"
		// militaryHold: non-economy production is held.
		+ pair( "militaryHold", jsonBool( militaryHold ) ) + ","
		+ pair( "economyRunning", jsonBool( s.economyRunning_ ) ) + ","
		+ pair( "attackGate", jsonString( attackGateOpen ? "open" : "closed" ) ) + ","
		+ pair( "defcon", jsonString( defConName( defCon ) ) ) + "}";

	writeLine( "{" + pair( "type", jsonString( "tick" ) ) + "," + pair( "t", timeText() ) + ","
		+ pair( "race", jsonString( raceName( race ) ) ) + "," + pair( "state", jsonString( state ) ) + ","
		+ pair( "since", jsonNumber( since, "%.3f" ) ) + "," + pair( "goal", jsonString( goal ) ) + ","
		+ pair( "s", sensors ) + "," + pair( "f", flags ) + "}" );
}

void MachLogAITelemetry::resetKills()
{
	for( size_t k = 0; k != MachPhys::N_RACES; ++k )
		for( size_t v = 0; v != MachPhys::N_RACES; ++v )
		{
			killedMachines_[ k ][ v ] = 0;
			killedConstructions_[ k ][ v ] = 0;
			killedValue_[ k ][ v ] = 0.0;
		}
}

void MachLogAITelemetry::noteDestroyed( MachPhys::Race killerRace, MachPhys::Race victimRace, const MachActor& victim )
{
	if( not enabled() or killerRace >= MachPhys::N_RACES or victimRace >= MachPhys::N_RACES )
		return;
	if( victim.objectIsMachine() )
		++killedMachines_[ killerRace ][ victimRace ];
	else if( victim.objectIsConstruction() )
		++killedConstructions_[ killerRace ][ victimRace ];
	else
		return;
	killedValue_[ killerRace ][ victimRace ] += victim.objectData().cost();
}

string MachLogAITelemetry::killSensors( MachPhys::Race race ) const
{
	string text;
	for( MachPhys::Race r = MachPhys::RED; r < MachPhys::N_RACES; r = static_cast< MachPhys::Race >( r + 1 ) )
	{
		if( r == race or raceIndex_[ r ] < 0 )
			continue;
		const string name = raceName( r );
		text += "," + pair( ( "killM_" + name ).c_str(), jsonInt( killedMachines_[ race ][ r ] ) );
		text += "," + pair( ( "killC_" + name ).c_str(), jsonInt( killedConstructions_[ race ][ r ] ) );
		text += "," + pair( ( "killV_" + name ).c_str(), jsonNumber( killedValue_[ race ][ r ], "%.0f" ) );
	}
	return text;
}

void MachLogAITelemetry::originalTick( const MachLogAIController& controller )
{
	if( not enabled() or not matchOpen_ )
		return;
	const MachPhys::Race race = controller.race();
	if( pOriginalReaders_[ race ] == NULL )
		pOriginalReaders_[ race ] = _NEW( MachLogAISensorReader );

	// ORIGINAL has no intel rules of its own and its contacts are not reported here, so the
	// observer reads the enemy army every tick.
	MachLogAIDifficultyData::TierParams params = MachLogAIDifficultyData::instance().params( MachLog::AI_DIFFICULTY_ORIGINAL );
	params.intelMode_ = MachLogAIDifficultyData::INTEL_FULL;
	MachLogAISensors sensors;
	pOriginalReaders_[ race ]->read( controller, params, &sensors );
	tick( race, MachLogAIBrain::originalStateDef().id_, matchStartTime_, "The original game's AI", sensors,
		false, true, MachLogRaces::instance().defCon( race ) );
}

void MachLogAITelemetry::transition( MachPhys::Race race, const char* from, const char* to, const string& why, int rule )
{
	if( not enabled() or not matchOpen_ )
		return;
	writeLine( "{" + pair( "type", jsonString( "transition" ) ) + "," + pair( "t", timeText() ) + ","
		+ pair( "race", jsonString( raceName( race ) ) ) + "," + pair( "from", jsonString( from ) ) + ","
		+ pair( "to", jsonString( to ) ) + "," + pair( "why", jsonString( why ) ) + "," + pair( "rule", jsonInt( rule ) ) + "}" );
}

void MachLogAITelemetry::decision( MachPhys::Race race, const char* kind, const string& text )
{
	if( not enabled() or not matchOpen_ )
		return;
	writeLine( "{" + pair( "type", jsonString( "decision" ) ) + "," + pair( "t", timeText() ) + ","
		+ pair( "race", jsonString( raceName( race ) ) ) + "," + pair( "kind", jsonString( kind ) ) + ","
		+ pair( "text", jsonString( text ) ) + "}" );
}

void MachLogAITelemetry::decision( MachPhys::Race race, const char* kind, const string& text, MATHEX_SCALAR x, MATHEX_SCALAR y )
{
	if( not enabled() or not matchOpen_ )
		return;
	writeLine( "{" + pair( "type", jsonString( "decision" ) ) + "," + pair( "t", timeText() ) + ","
		+ pair( "race", jsonString( raceName( race ) ) ) + "," + pair( "kind", jsonString( kind ) ) + ","
		+ pair( "text", jsonString( text ) ) + "," + pair( "x", jsonNumber( x, "%.0f" ) ) + ","
		+ pair( "y", jsonNumber( y, "%.0f" ) ) + "}" );
}

/* //////////////////////////////////////////////////////////////// */

void MachLogAITelemetry::update()
{
	if( not enabled() or not matchOpen_ )
		return;
	const PhysAbsoluteTime timeNow = SimManager::instance().currentTime();
	if( timeNow < nextSnapshotTime_ )
		return;
	nextSnapshotTime_ = timeNow + snapshotInterval_;
	writeSnapshot();
}

void MachLogAITelemetry::writeSnapshot()
{
	const MachLogRaces& races = MachLogRaces::instance();
	string machines;
	string constructions;
	char buffer[ 64 ];

	const MachLogRaces::Objects& objects = races.objects();
	for( MachLogRaces::Objects::const_iterator i = objects.begin(); i != objects.end(); ++i )
	{
		const MachActor& actor = **i;
		if( actor.isDead() )
			continue;
		const MachPhys::Race race = actor.race();
		if( race >= MachPhys::N_RACES or raceIndex_[ race ] < 0 )
			continue;

		const MexPoint3d& position = actor.position();
		const long x = lround( position.x() );
		const long y = lround( position.y() );
		if( actor.objectIsMachine() )
		{
			const char kind = machineKind( actor.objectType() );
			if( kind == 0 )
				continue;
			snprintf( buffer, sizeof( buffer ), "[%d,\"%c\",%ld,%ld,%lu]", raceIndex_[ race ], kind, x, y,
				_STATIC_CAST( unsigned long, actor.id() ) );
			if( machines.length() > 0 )
				machines += ",";
			machines += buffer;
		}
		else if( actor.objectIsConstruction() )
		{
			const char kind = constructionKind( actor.objectType() );
			if( kind == 0 )
				continue;
			snprintf( buffer, sizeof( buffer ), "[%d,\"%c\",%ld,%ld,%d,%lu]", raceIndex_[ race ], kind, x, y,
				actor.asConstruction().isComplete() ? 1 : 0, _STATIC_CAST( unsigned long, actor.id() ) );
			if( constructions.length() > 0 )
				constructions += ",";
			constructions += buffer;
		}
	}

	writeLine( "{" + pair( "type", jsonString( "snapshot" ) ) + "," + pair( "t", timeText() ) + ","
		+ pair( "u", "[" + machines + "]" ) + "," + pair( "b", "[" + constructions + "]" ) + "}" );
}

/* End AITELEM.CPP **************************************************/

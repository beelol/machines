/*
 * S P A W N T E S T . C P P
 * (c) Charybdis Limited, 1998. All Rights Reserved
 */

#include "machlog/spawntest.hpp"

#include <cstdlib>
#include <cstdio>
#include <cmath>
#include <iostream>
#include <vector>
#include <string>
#include <sstream>

#include "ctl/list.hpp"
#include "ctl/pvector.hpp"
#include "mathex/point2d.hpp"
#include "mathex/point3d.hpp"
#include "mathex/vec2.hpp"
#include "sim/manager.hpp"
#include "machphys/machphys.hpp"
#include "machphys/levels.hpp"
#include "machlog/actmaker.hpp"
#include "machlog/actor.hpp"
#include "machlog/cntrl.hpp"
#include "machlog/machine.hpp"
#include "machlog/move.hpp"
#include "machlog/planet.hpp"
#include "machlog/pod.hpp"
#include "machlog/races.hpp"
#include "machlog/resitem.hpp"
#include "machlog/restree.hpp"
#include "machlog/spacial.hpp"

namespace
{
	struct Spawned
	{
		std::string name;
		UtlId id;
		MexPoint2d start;
	};

	struct State
	{
		bool pending = false;	// a match was loaded and nothing was spawned yet
		bool checked = true;
		double spawnTime = 0;
		double checkSecs = 60;
		MachPhys::Race race = MachPhys::RED;
		std::vector< Spawned > spawned;
		std::vector< MexPoint2d > used;
	};

	State& state()
	{
		static State s;
		return s;
	}

	const char* typeName( MachLog::ObjectType t )
	{
		switch( t )
		{
			case MachLog::AGGRESSOR: return "AGGRESSOR";
			case MachLog::ADMINISTRATOR: return "ADMINISTRATOR";
			case MachLog::APC: return "APC";
			case MachLog::CONSTRUCTOR: return "CONSTRUCTOR";
			case MachLog::GEO_LOCATOR: return "GEO_LOCATOR";
			case MachLog::RESOURCE_CARRIER: return "RESOURCE_CARRIER";
			case MachLog::SPY_LOCATOR: return "SPY_LOCATOR";
			case MachLog::TECHNICIAN: return "TECHNICIAN";
			default: return NULL;
		}
	}

	const char* subName( MachLog::ObjectType t, int sub )
	{
		static const char* agg[] = { "GRUNT", "ASSASSIN", "KNIGHT", "BALLISTA", "NINJA" };
		static const char* adm[] = { "BOSS", "OVERSEER", "COMMANDER" };
		static const char* con[] = { "DOZER", "BUILDER", "BEHEMOTH" };
		static const char* tec[] = { "LAB_TECH", "TECH_BOY", "BRAIN_BOX" };
		switch( t )
		{
			case MachLog::AGGRESSOR: return sub >= 0 and sub < 5 ? agg[ sub ] : "?";
			case MachLog::ADMINISTRATOR: return sub >= 0 and sub < 3 ? adm[ sub ] : "?";
			case MachLog::CONSTRUCTOR: return sub >= 0 and sub < 3 ? con[ sub ] : "?";
			case MachLog::TECHNICIAN: return sub >= 0 and sub < 3 ? tec[ sub ] : "?";
			default: return "";
		}
	}

	// Hardware levels the engine's level table accepts for this type/subtype.
	bool levelValid( MachLog::ObjectType t, int sub, int hw )
	{
		MachPhysLevels& lv = MachPhysLevels::instance();
		switch( t )
		{
			case MachLog::AGGRESSOR: return lv.levelValid( (MachPhys::AggressorSubType)sub, hw );
			case MachLog::ADMINISTRATOR: return lv.levelValid( (MachPhys::AdministratorSubType)sub, hw );
			case MachLog::CONSTRUCTOR: return lv.levelValid( (MachPhys::ConstructorSubType)sub, hw );
			case MachLog::TECHNICIAN: return lv.levelValid( (MachPhys::TechnicianSubType)sub, hw );
			case MachLog::APC: return lv.levelValid( MachPhys::APC, hw );
			case MachLog::GEO_LOCATOR: return lv.levelValid( MachPhys::GEO_LOCATOR, hw );
			case MachLog::RESOURCE_CARRIER: return lv.levelValid( MachPhys::RESOURCE_CARRIER, hw );
			case MachLog::SPY_LOCATOR: return lv.levelValid( MachPhys::SPY_LOCATOR, hw );
			default: return false;
		}
	}

	bool farFromUsed( const MexPoint2d& p )
	{
		for( const MexPoint2d& u : state().used )
			if( u.sqrEuclidianDistance( p ) < 16.0 * 16.0 )
				return false;
		return true;
	}

	// A free point on rings around the centre, at least 16 m from earlier spawns. Bounded.
	bool freePointNear( const MexPoint2d& centre, MATHEX_SCALAR minRadius, MexPoint2d* pResult )
	{
		for( MATHEX_SCALAR r = minRadius; r < minRadius + 400; r += 16 )
		{
			const int n = 8 + int( r / 8 );
			for( int i = 0; i < n; ++i )
			{
				const double a = 2 * M_PI * i / n;
				MexPoint2d p( centre.x() + r * cos( a ), centre.y() + r * sin( a ) );
				if( farFromUsed( p ) and MachLogSpacialManipulation::pointIsFree( p, 12.0 ) )
				{
					*pResult = p;
					return true;
				}
			}
		}
		return false;
	}

	void spawnAll()
	{
		State& s = state();
		MachLogRaces& races = MachLogRaces::instance();

		bool found = false;
		for( int r = 0; r != MachPhys::N_RACES and not found; ++r )
		{
			const MachPhys::Race race = (MachPhys::Race)r;
			if( races.pods( race ).empty() )
				continue;
			if( races.controller( race ).type() == MachLogController::AI_CONTROLLER )
			{
				s.race = race;
				found = true;
			}
		}
		if( not found )
		{
			std::cerr << "[SPAWN] no AI race with a pod; nothing spawned" << std::endl;
			s.checked = true;
			return;
		}

		const MexPoint2d pod( races.pods( s.race ).front()->position() );
		std::cerr << "[SPAWN] race " << int( s.race ) << " pod " << pod << std::endl;

		// Every machine item in the global research tree.
		const MachLogResearchTree::ResearchItems& items = races.researchTree().researchItems();
		std::vector< std::string > listed;
		int failed = 0;
		for( MachLogResearchItem* pItem : items )
		{
			const MachLog::ObjectType t = pItem->objectType();
			if( typeName( t ) == NULL )
				continue;
			const int sub = pItem->subType();
			const int hw = pItem->hwLevel();
			int sw = pItem->swLevel( s.race );
			if( sw < 1 )
				sw = 1;
			const MachPhys::WeaponCombo wc = pItem->weaponCombo();

			char name[ 160 ];
			if( wc != MachPhys::N_WEAPON_COMBOS )
			{
				std::ostringstream wcs;
				wcs << wc;
				std::snprintf( name, sizeof( name ), "%s %s hw%d %s", typeName( t ), subName( t, sub ), hw, wcs.str().c_str() );
			}
			else
				std::snprintf( name, sizeof( name ), "%s %s hw%d", typeName( t ), subName( t, sub ), hw );
			listed.push_back( std::string( typeName( t ) ) + "/" + subName( t, sub ) + "/" + std::to_string( hw ) );

			if( not levelValid( t, sub, hw ) )
			{
				std::cerr << "[SPAWN] " << name << " SKIPPED (level table rejects it)" << std::endl;
				continue;
			}
			MexPoint2d at;
			if( not freePointNear( pod, 40, &at ) )
			{
				std::cerr << "[SPAWN] " << name << " SKIPPED (no free ground near the pod)" << std::endl;
				++failed;
				continue;
			}
			s.used.push_back( at );
			MachLogMachine* pMachine = MachLogActorMaker::newLogMachine( t, sub, hw, sw, s.race, MexPoint3d( at.x(), at.y(), 0 ), wc );
			Spawned sp;
			sp.name = name;
			sp.id = pMachine->id();
			sp.start = MexPoint2d( pMachine->position() );
			s.spawned.push_back( sp );

			// Order a move of about 60 m, away from the pod.
			MexPoint2d dest;
			MexVec2 away( at.x() - pod.x(), at.y() - pod.y() );
			const MATHEX_SCALAR len = away.modulus();
			MexPoint2d target( at.x() + ( len > 1 ? away.x() / len : 1 ) * 60, at.y() + ( len > 1 ? away.y() / len : 0 ) * 60 );
			if( not MachLogSpacialManipulation::pointIsFree( target, 12.0 ) and not freePointNear( target, 0, &target ) )
				target = MexPoint2d( pod.x(), pod.y() + 80 );
			pMachine->newOperation( _NEW( MachLogMoveToOperation( pMachine, MexPoint3d( target.x(), target.y(), 0 ) ) ) );
		}

		// Levels the level table accepts but the research tree does not list.
		struct Kind { MachLog::ObjectType t; int nSub; };
		const Kind kinds[] = { { MachLog::AGGRESSOR, 5 }, { MachLog::ADMINISTRATOR, 3 }, { MachLog::CONSTRUCTOR, 3 },
			{ MachLog::TECHNICIAN, 3 }, { MachLog::APC, 1 }, { MachLog::GEO_LOCATOR, 1 }, { MachLog::RESOURCE_CARRIER, 1 },
			{ MachLog::SPY_LOCATOR, 1 } };
		for( const Kind& k : kinds )
			for( int sub = 0; sub < k.nSub; ++sub )
				for( int hw = 1; hw <= 5; ++hw )
				{
					if( not levelValid( k.t, sub, hw ) )
						continue;
					const std::string key = std::string( typeName( k.t ) ) + "/" + subName( k.t, sub ) + "/" + std::to_string( hw );
					bool inTree = false;
					for( const std::string& l : listed )
						inTree = inTree or l == key;
					if( not inTree )
						std::cerr << "[SPAWN] " << typeName( k.t ) << " " << subName( k.t, sub ) << " hw" << hw
							<< " SKIPPED (valid level, not in data/global.rst: no weapon combo/research item)" << std::endl;
				}

		std::cerr << "[SPAWN] spawned " << s.spawned.size() << " machines, " << failed << " without room" << std::endl;
	}

	void checkAll()
	{
		State& s = state();
		MachLogRaces& races = MachLogRaces::instance();
		int moved = 0, stuck = 0, dead = 0;
		for( const Spawned& sp : s.spawned )
		{
			const char* verdict;
			double dist = 0;
			if( not races.actorExists( sp.id ) )
			{
				verdict = "DEAD";
				++dead;
			}
			else
			{
				MachActor& a = races.actor( sp.id );
				dist = sp.start.euclidianDistance( MexPoint2d( a.position() ) );
				if( dist >= 5.0 )
				{
					verdict = "moved";
					++moved;
				}
				else
				{
					verdict = "STUCK";
					++stuck;
				}
			}
			std::cerr << "[SPAWN] " << sp.name << " id " << sp.id << " " << verdict << " " << int( dist ) << "m" << std::endl;
		}
		std::cerr << "[SPAWN] summary: spawned " << s.spawned.size() << " moved " << moved << " stuck " << stuck
			<< " dead " << dead << std::endl;
	}
}

//static
bool MachLogSpawnTest::enabled()
{
	static const bool on = getenv( "MACH_SPAWN_TEST" ) != NULL and atoi( getenv( "MACH_SPAWN_TEST" ) ) != 0;
	return on;
}

//static
void MachLogSpawnTest::matchLoaded()
{
	State& s = state();
	s.pending = true;
	s.checked = false;
	s.spawned.clear();
	s.used.clear();
	const char* pSecs = getenv( "MACH_SPAWN_CHECK_SECS" );
	s.checkSecs = pSecs ? atof( pSecs ) : 60.0;
}

//static
void MachLogSpawnTest::update()
{
	State& s = state();
	if( s.checked and not s.pending )
		return;
	const double now = SimManager::instance().currentTime();
	if( s.pending )
	{
		// Let the match settle for a second of game time.
		if( now < 1.0 )
			return;
		s.pending = false;
		s.spawnTime = now;
		spawnAll();
		return;
	}
	if( now - s.spawnTime >= s.checkSecs )
	{
		s.checked = true;
		checkAll();
	}
}

/* End SPAWNTEST.CPP ************************************************/

/*
 * A I B R A I N . H P P
 * (c) Charybdis Limited, 1998. All Rights Reserved
 */

/*
    MachLogAIBrain

    The commander of a tiered (Easy/Medium/Hard) skirmish AI: an explicit state machine
    (BOOTSTRAP, BUILD_UP, ASSAULT, DEFEND, RECOVER) ticked by MachLogAIController::update().
    The state decides the levers: which factory production and research is held and which
    constructions a constructor may start (both protect the economy until ore flows), which
    attack squads may ask for machines (production focus), the priorities of the queued
    constructions, when attack squads may set off (in waves), and the race's DefCon.

    One instance per tiered AI controller; ORIGINAL (campaign) AIs have none. It is never
    saved: after a load it starts again in BOOTSTRAP. Deterministic (no random numbers).

    The states and transitions live in one table (stateDef(), transitionDef()) that drives
    the logic and is also written to the telemetry log, so a drawn diagram matches the code.
*/

#ifndef _MACHLOG_AIBRAIN_HPP
#define _MACHLOG_AIBRAIN_HPP

#include "base/base.hpp"
#include "ctl/vector.hpp"
#include "stdlib/string.hpp"
#include "phys/phys.hpp"
#include "machphys/machphys.hpp"
#include "machlog/machlog.hpp"
#include "machlog/aidifdat.hpp"
#include "machlog/cntrl_ai.hpp"
#include "machlog/aiintel.hpp"

class MexPoint3d;
class MachActor;
class MachLogMachine;
class MachLogSquadron;
class MachLogProductionUnit;

// What an AI can see of the game, read once per brain tick. Read-only.
struct MachLogAISensors
{
	int		bmu_;
	double	income_;			// BMUs mined per minute over the last 60s
	int		mines_;				// mines whose construction is complete
	int		minesBuilding_;		// ...and the rest
	int		carriers_;
	int		surveyed_;			// mineral sites this race discovered
	int		known_;				// mineral sites this AI knows of
	int		army_;				// aggressors + administrators
	int		armyHome_;			// ...of those, within HOME_RADIUS of the pod
	int		armyOut_;			// ...and the rest
	int		ready_;				// machines in attack squads that would leave if the gate opened now
	int		readySquads_;		// the squads they are in
	int		waveTarget_;		// set by the brain (0 for ORIGINAL)
	int		enemyArmy_;			// largest hostile army, as of the last intel refresh
	int		threat_;			// hostile fighting machines within DEFEND_RADIUS of the pod
	int		constructors_;
	int		factories_;			// military factories, complete or under construction
	int		constructions_;
	int		score_;
	int		milBuilt_;
	int		kills_;
	int		losses_;
	bool	economyRunning_;	// this race has ever delivered ore
	// Strength = MachActor::militaryStrength() (cost x hit point ratio), summed.
	double	armyStrength_;		// all fighting machines
	double	readyStrength_;		// the ready ones
	double	outStrength_;		// fighting machines on the rampage (the wave), wherever they are
	// Set by the brain (0 / -1 for ORIGINAL).
	double	nearEnemyStrength_;	// hostile fighting machines and turrets near those out
	int		target_;			// race the next/current wave is aimed at (-1: none)
	double	targetStrength_;	// what the advantage check compares with: its army at home + base defences, as this AI knows them
	double	targetHome_;		// of that, its fighting machines within HOME_RADIUS of its base (CONTACT: whole head count x our unit strength)
	double	targetDefence_;		// of that, its turrets within HOME_RADIUS of its base (0 under CONTACT)
	double	advantage_;			// matchup advantage of the ready machines over the target
};

// Fills MachLogAISensors and keeps the little history some sensors need (income, intel).
class MachLogAISensorReader
{
public:
	MachLogAISensorReader();

	void read( const MachLogAIController&, const MachLogAIDifficultyData::TierParams&, MachLogAISensors* );

	// handleEnemyContact fired: under INTEL_MODE CONTACT the enemy army is re-read next tick.
	void noteEnemyContact();

	// The machines counted in ready / outStrength by the last read(); valid until the next.
	typedef ctl_vector< const MachLogMachine* > MachineList;
	const MachineList& readyMachines() const;
	const MachineList& outMachines() const;

private:
	struct MinedSample
	{
		PhysAbsoluteTime				time_;
		MachPhys::BuildingMaterialUnits	mined_;
	};
	ctl_vector< MinedSample >	minedSamples_;
	int							enemyArmy_;
	PhysAbsoluteTime			nextIntelTime_;
	bool						contactSinceRefresh_;
	MachineList					ready_;
	MachineList					out_;
};

class MachLogAIBrain
{
public:
	enum State { BOOTSTRAP, BUILD_UP, ASSAULT, DEFEND, RECOVER, N_STATES };

	struct StateDef
	{
		State		state_;
		const char*	id_;
		const char*	label_;
		const char*	goal_;
	};

	typedef bool ( *Guard )( const MachLogAIBrain&, string* pWhy );

	struct TransitionDef
	{
		State		from_;
		State		to_;
		const char*	label_;
		const char*	when_;
		Guard		guard_;
	};

	MachLogAIBrain( MachLogAIController* pController, MachLog::AIDifficulty );
	~MachLogAIBrain();

	// One brain tick: sense, maybe change state, then apply the levers to the construction
	// queue and the race's DefCon.
	void update( MachLogAIController::ProductionList* pConstructionList );

	// Levers read by other classes.
	// Factory production of a non-economy machine is held (see economyHold()).
	bool holdsProduction( MachLog::ObjectType ) const;
	// Hardware labs pay nothing for research.
	bool holdsResearch() const;
	// In RECOVER with RECOVER_STIPEND, a broke payment for this economy item still adds 1 BMU.
	bool grantsEconomyStipend( MachLog::ObjectType ) const;
	// Budget for a construction a constructor is about to be given: economy constructions
	// always pass; while the economy is protected, others need cost + ECONOMY_RESERVE + the
	// unpaid cost of constructions in progress. Logs a deferral (at most once a minute).
	bool constructionAffordable( const MachLogProductionUnit& );
	bool attackGateOpen() const;
	// A forced wave (ATTACK_TIMEOUT) is going out and this attack squad goes with it even below
	// its MINIMUM (at least one machine): every attack squad except those still being filled.
	bool squadJoinsForcedWave( const MachLogSquadron& ) const;
	// FORCED_HOME_GUARD: while a forced wave's window is open, this machine was picked to stay
	// home as the guard (it does not go on the rampage with its squad).
	bool isHomeGuard( const MachLogMachine& ) const;
	// ...and every machine of this squad was, so the squad waits at its assembly point.
	bool squadHeldAsHomeGuard( const MachLogSquadron& ) const;
	bool mineRequestsUrgent() const;
	// Production focus: squads without an attack operation always may; attack squads only
	// if they are among the first PRODUCTION_FOCUS (script order) that are incomplete and
	// buildable now. The set is worked out once per tick.
	bool squadMayRequestMachine( int squadIndex );

	// Sets the priorities of the queued constructions from the state. Also called before
	// every construction pick, so the order holds from the start of the match.
	void applyConstructionPriorities( MachLogAIController::ProductionList* pConstructionList );

	void noteEnemyContact();

	// Fighting smart (all for tiered AIs only; see knowledge/ai-difficulty.md).
	// The race the current or next wave is aimed at, N_RACES if none.
	MachPhys::Race targetRace() const;
	// A rampaging squad's group target: keeps pNearest (the engine's nearest target, may be
	// NULL) when it is within engaging distance of the lead machine, else picks the target
	// race's actor nearest the lead weighted by the squad's matchup against it. True if it
	// set *ppTarget.
	bool steerSquadTarget( const MachLogSquadron&, const MachActor& lead, MachActor* pNearest, MachActor** ppTarget );
	// For a machine of a wave with no target of its own: the target race's actor within reach
	// it matches up best against, or NULL.
	MachActor* preferredTargetFor( const MachLogMachine& );
	// Counter-leaning production: may swap *pProd (an attack squad's next request; slot = the
	// squad's machine count, so one request gets one decision) for another missing machine of
	// the squad or another make of the same type that a factory can build now, if it matches
	// up better against the target; at most COUNTER_LEAN of requests are swapped.
	void leanMachineRequest( int squadIndex, size_t slot, MachLogProductionUnit* pProd );

	// The mine loop queued a mine request.
	void noteMineQueued( bool urgent, const MexPoint3d& position );

	State state() const;
	const string& goal() const;
	const MachLogAISensors& sensors() const;
	// One line for the dev overlay.
	string overlayLine() const;

	// The state machine's table.
	static const StateDef& stateDef( State );
	static size_t nTransitions();
	static const TransitionDef& transitionDef( size_t index );
	static const char* stateId( State );

	// All dev overlay lines, one per AI in the game.
	static string devOverlayText();

	// Not a brain state: what telemetry calls an ORIGINAL AI, which has no brain. Listed
	// with the states in the log's meta line only when such an AI is in the match.
	static const StateDef& originalStateDef();

	void CLASS_INVARIANT;

private:
	MachLogAIBrain( const MachLogAIBrain& );
	MachLogAIBrain& operator =( const MachLogAIBrain& );

	const MachLogAIDifficultyData::TierParams& params() const;
	PhysAbsoluteTime timeInState() const;
	int waveTarget() const;
	bool windowOpen() const;
	bool tooEarlyToAttack() const;
	// Live, not the last tick's: factories, labs and constructors ask between ticks.
	bool economyRunningNow() const;
	// Not economyRunning and bank <= ECONOMY_RESERVE, or RECOVER: non-economy spending stops.
	bool economyHold() const;
	// Construction budget in force: not economyRunning, or RECOVER.
	bool economyProtected() const;
	bool isEconomyMachine( MachLog::ObjectType ) const;
	static bool isEconomyConstruction( MachLog::ObjectType );

	void enterState( State newState, const TransitionDef&, const string& why );
	void refreshProductionFocus();
	void reportProductionFocus();
	void applyDefCon();
	void reportGate();
	void updateGoal();
	void decide( const char* kind, const string& text );
	void decideAt( const char* kind, const string& text, const MexPoint3d& position );
	void writeTick() const;

	void assessForces();
	void chooseTarget( const char* why );
	double raceStrength( const MachLogAIIntel::RaceIntel& ) const;
	void reportAdvantage();
	// What a forced wave would take: forcible_, forcedExtra_, keptHome_.
	void assessForcedWave();
	// An attack squad below its MINIMUM that production is filling now (in the focus set)
	// stays home as the defence when a forced wave leaves.
	bool keptHomeInForcedWave( int squadIndex, const MachLogSquadron& ) const;
	// From the machines a forced wave would take (forceCandidates_), pick the home guard
	// (FORCED_HOME_GUARD): best defenders first by matchup against the largest hostile army.
	void chooseHomeGuard();
	PhysRelativeTime timeWithoutWave() const;
	void recallWave();
	double counterScore( const MachLogAIKind&, const MachLogAIIntel::Composition& );
	double squadScoreAgainst( const MachLogSquadron&, const MachLogAIKind& target );

	// Transition guards, in table order. Each fills *pWhy with the actual numbers when it holds.
	static bool threatHigh( const MachLogAIBrain&, string* pWhy );
	static bool threatVeryHigh( const MachLogAIBrain&, string* pWhy );
	static bool incomeUp( const MachLogAIBrain&, string* pWhy );
	static bool bootstrapTimedOut( const MachLogAIBrain&, string* pWhy );
	static bool economyCollapsed( const MachLogAIBrain&, string* pWhy );
	static bool waveReady( const MachLogAIBrain&, string* pWhy );
	static bool buildUpTimedOut( const MachLogAIBrain&, string* pWhy );
	static bool forcedAttack( const MachLogAIBrain&, string* pWhy );
	static bool waveLosing( const MachLogAIBrain&, string* pWhy );
	static bool waveSpent( const MachLogAIBrain&, string* pWhy );
	static bool nextWaveReady( const MachLogAIBrain&, string* pWhy );
	static bool assaultTimedOut( const MachLogAIBrain&, string* pWhy );
	static bool clearToBootstrap( const MachLogAIBrain&, string* pWhy );
	static bool clearToBuildUp( const MachLogAIBrain&, string* pWhy );
	static bool clearToAssault( const MachLogAIBrain&, string* pWhy );
	static bool incomeRestored( const MachLogAIBrain&, string* pWhy );
	bool threatCleared( string* pWhy ) const;

	static const StateDef		states_[ N_STATES ];
	static const TransitionDef	transitions_[];

	MachLogAIController*		pController_;
	MachLog::AIDifficulty		difficulty_;
	MachLogAISensorReader		reader_;
	MachLogAISensors			sensors_;
	State						state_;
	PhysAbsoluteTime			stateSince_;
	State						returnState_;		// where DEFEND goes back to
	int							wavesLaunched_;
	int							launched_;			// ready machines when the current wave was released
	PhysAbsoluteTime			noWaveSince_;		// the last wave ended (or the match started)
	bool						forcedWave_;		// the current wave was forced (ATTACK_TIMEOUT)
	int							forcible_;			// machines a forced wave would take now
	int							forcedExtra_;		// of those, from squads below their MINIMUM
	int							keptHome_;			// machines at home kept back in squads being filled
	typedef ctl_vector< const MachLogMachine* > MachinePtrs;
	MachinePtrs					forceCandidates_;	// machines a forced wave would take now
	MachinePtrs					guardPick_;			// of those, the home guard (best defenders first)
	int							guard_;				// guardPick_.size()
	string						guardWhy_;			// how its size was worked out, and who
	ctl_vector< unsigned long >	guardIds_;			// the guard of the forced wave out (actor ids)
	PhysAbsoluteTime			windowSince_;		// the gate has been open since (this stretch)
	PhysRelativeTime			windowLeft_;		// of this wave's ASSAULT_WINDOW, from windowSince_
	ctl_vector< int >			focus_;				// attack squads allowed to ask for machines
	bool						focusValid_;
	ctl_vector< int >			reportedFocus_;		// as last logged
	PhysAbsoluteTime			collapseSince_;		// economyCollapsed condition true since (-1: not)
	PhysAbsoluteTime			threatClearSince_;	// threat == 0 since (-1: not)
	string						goal_;
	string						lastWhy_;
	// The gate decision as last logged, so it is repeated only when it changes.
	State						gateReportState_;
	int							gateReportSquads_;
	PhysAbsoluteTime			nextGateReportTime_;
	PhysAbsoluteTime			nextDeferReportTime_;	// construction deferral logged again from
	// Construction priorities already raised, so each raise is logged once.
	bool						factoryRaised_;
	bool						smelterRaised_;
	bool						labRaised_;
	bool						lastHold_;			// non-economy hold as of the last tick, for logging

	// Fighting smart.
	MachLogAIIntel				intel_;
	MachPhys::Race				target_;			// N_RACES: none
	string						targetWhy_;			// how it was chosen (numbers)
	MachLogAIIntel::Composition	armyComp_;
	MachLogAIIntel::Composition	readyComp_;
	MachLogAIIntel::Composition	outComp_;
	MachLogAIIntel::Composition	nearComp_;
	double						unitStrength_;		// mean strength of one of our fighting machines
	bool						attackOk_;			// ready strength x advantage >= ATTACK_ADVANTAGE x target
	string						attackWhy_;
	bool						losing_;			// the wave out is losing (RETREAT_RATIO)
	string						losingWhy_;
	double						outAdvantage_;
	bool						advReported_;		// attackOk_ as last logged
	PhysAbsoluteTime			nextAdvReportTime_;
	int							leanRequests_;
	int							leaned_;
	struct LeanMemo
	{
		int						squad_;
		size_t					slot_;
		bool					leaned_;
		MachLog::ObjectType		type_;		// the swapped-in machine, if leaned_
		int						subType_;
		int						hwLevel_;
		int						swLevel_;
		MachPhys::WeaponCombo	combo_;
	};
	ctl_vector< LeanMemo >		leanMemo_;
};

#endif

/* End AIBRAIN.HPP **************************************************/

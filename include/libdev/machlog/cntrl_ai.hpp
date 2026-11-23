/*
 * C N T R L _ A I . H P P 
 * (c) Charybdis Limited, 1997. All Rights Reserved
 */

/*
 * MachLogAIController represents the top of the
 * logical command heirarchy. I.e. it is the entity responsible
 * (for an NPC) of making the strategic desicions. This includes such things 
 * as creating administrator patrols.
 */

#ifndef _MACHLOG_CONTROLR_AI_HPP
#define _MACHLOG_CONTROLR_AI_HPP

//#include "ctl/pvector.hpp"
//#include "ctl/list.hpp"

//#include "utility/linetok.hpp"
#include "machphys/machphys.hpp"

#include "machlog/machlog.hpp"
#include "machlog/message.hpp"
//#include "machlog/pod.hpp"

#include "machlog/cntrl.hpp"
#include "stdlib/strfwd.hpp"

/* //////////////////////////////////////////////////////////////// */
class MachLogFactory;
class MachLogProductionUnit;
class MachLogMachine;
class MexPoint2d;
class MexPoint3d;
class W4dEntity;
class MachLogRace;
class MachLogSquadron;
struct DesiredMachineData;
class MachLogAIStrategicProductionUnit;
class UtlLineTokeniser;
class MachLogAIControllerImpl;
class MachLogAIBrain;
class MachLogTaskAttackOperation;
class SysPathName;
template < class X > class ctl_pvector;
template < class X > class ctl_list;

class MachLogAIController
: public MachLogController
{
public:
	typedef ctl_list< MachLogProductionUnit* >	ProductionList;

	MachLogAIController( MachLogRace* logRace, W4dEntity* pPhysObject, const string& AIStrategicRules,
						 MachLog::AIDifficulty difficulty = MachLog::AI_DIFFICULTY_ORIGINAL );

	virtual ~MachLogAIController();

	MachLog::AIDifficulty difficulty() const;

	// True if this AI knows there is a mineral site at this position, from its difficulty
	// tier's map knowledge or its own surveying. Knowing a site does not allow mining it:
	// a locator must survey it first. It only tells the locate squads where to go.
	bool knowsMineralSiteAt( const MexPoint3d& position ) const;

	// Mineral sites this AI knows of (map knowledge plus its own surveys). Read-only.
	size_t nKnownMineralSites() const;

	// The strategy script this AI was built from (its rules without the tier suffix).
	string scriptPath() const;

	// The commander brain's levers (see MachLogAIBrain). An ORIGINAL AI has no brain:
	// it never holds production or research, gets no stipend, and its attack gate is always open.
	bool holdsProduction( MachLog::ObjectType ) const;
	bool holdsResearch() const;
	bool grantsEconomyStipend( MachLog::ObjectType ) const;
	bool attackGateOpen() const;

	// Production focus: may this squad (index in the race's squadrons) ask a factory for its
	// missing machine now? Always true for an ORIGINAL AI.
	bool squadMayRequestMachine( int squadIndex ) const;

	// NULL for an ORIGINAL AI.
	const MachLogAIBrain* brain() const;
	MachLogAIBrain* brain();

	// inherited from MachLogCanCommunicate...
	virtual void sendMessage( MachLogCommsId to, const MachLogMessage& ) const;
	virtual void receiveMessage( const MachLogMessage& );

	//inherited from MachLogCanAdminister
	virtual void handleIdleTechnician( MachLogCommsId );
	virtual void handleIdleAdministrator( MachLogCommsId );
	
	virtual PhysRelativeTime update( const PhysRelativeTime& maxCPUTime, MATHEX_SCALAR );

//	void moveOutOfTheWay( MachLogMachine * pObj );

	void readRules( const SysPathName& );

	virtual void doOutputOperator( ostream& ) const;

	void addConstructionProductionUnit( MachLogProductionUnit* );
	//go through each of the existing construction production units.
	//if the production units are == and the global transforms are equal then do not post this
	//production unit but delete it instead.
	void addUniqueConstructionProductionUnit( MachLogProductionUnit* pProd );
	bool hasWaitingConstruction();
	bool getHighestPriorityConstruction( MachLogProductionUnit* );

	void addDesiredMachine( MachLogProductionUnit*, int desiredNumber );
	//these two functions allow the AI controller to match how many machines it has
	//against the desired number at all times.
	void machineCreated( const MachLogMachine& );
	void machineDestroyed( const MachLogMachine& );

	friend ostream& operator<<( ostream&, const MachLogAIController& );

	PER_MEMBER_PERSISTENT_VIRTUAL( MachLogAIController );
	PER_FRIEND_READ_WRITE( MachLogAIController );

	enum ResearchInterest { HARDWARE, SOFTWARE };

	void checkForDynamicAllies( bool );
	bool checkForDynamicAllies() const;
	
	static PhysRelativeTime allyUpdateInterval();

private:
	friend class MachLogAIControllerImpl;
	// Returns the attack operation it created, if any, so readRules can clamp its MINIMUM.
	MachLogTaskAttackOperation* createCorrectSquadronOperation( MachLogSquadron*, const UtlLineTokeniser& );

	typedef ctl_pvector< DesiredMachineData >	DesiredMachineList;
	typedef ctl_pvector< MachLogAIStrategicProductionUnit > StrategicProductionList	;

	bool hasMineOnSite( const MexPoint2d& pos ) const;
	// Tiered AIs only: a fresh commander brain (construction and after a load).
	void createBrainIfTiered();
	void handleEnemyContact( const MachLogMessage& );

	// Tier rules, all deterministic and driven by the difficulty chart
	// (MachLogAIDifficultyData). Called on a cadence from update(); the commander's
	// decisions (including DefCon) are MachLogAIBrain's.
	void seedKnownSitesIfNeeded();
	bool isSiteKnown( size_t siteIndex ) const;
	void reviewEconomy();
	void reviewScouting();
	
	///////////////////////////////

	
	///////////////////////////////

	void deleteHolographAtPosition( const MexPoint3d& pos );

	///////////////////////////////
	
	PER_FRIEND_ENUM_PERSISTENT( ResearchInterest );
	MachLogAIControllerImpl*		pImpl_;

};

//private nested class for generating production list for race as a whole
struct DesiredMachineData
{
	MachLogProductionUnit*	pProdUnit_;
	int						desiredNumber_;
	int						actualNumber_;
	PER_MEMBER_PERSISTENT_DEFAULT( DesiredMachineData );
	PER_FRIEND_READ_WRITE( DesiredMachineData );
};


PER_DECLARE_PERSISTENT( MachLogAIController );
PER_DECLARE_PERSISTENT( DesiredMachineData );
/* //////////////////////////////////////////////////////////////// */

#endif	/*	#ifndef _MACHLOG_CONTROLR_AI_HPP	*/

/* End CONTROLR.HPP *************************************************/

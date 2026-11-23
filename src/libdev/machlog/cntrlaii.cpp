/*
 * C N T R L A I I . C P P 
 * (c) Charybdis Limited, 1998. All Rights Reserved
 */

//  Definitions of non-inline non-template methods and global functions

#include "machlog/internal/cntrlaii.hpp"
#include "machlog/produnit.hpp"
#include "machlog/aidifdat.hpp"

PER_DEFINE_PERSISTENT( MachLogAIStrategicProductionUnit );
PER_DEFINE_PERSISTENT( MachLogAIControllerImpl );

MachLogAIControllerImpl::MachLogAIControllerImpl( const string& AIStrategicRules, MachLog::AIDifficulty difficulty )
:	rules_( AIStrategicRules ),
    researchInterest_( MachLogAIController::HARDWARE ),
    difficulty_( difficulty ),
    nextEconomyReviewTime_( 0.0 ),
    nextScoutReviewTime_( 0.0 ),
    prevBMUs_( 0 ),
    reservedBMUs_( 0 ),
    nextMineReviewTime_( 0.0 ),
    pBrain_( NULL )
{

    TEST_INVARIANT;
}

MachLogAIControllerImpl::~MachLogAIControllerImpl()
{
    TEST_INVARIANT;

}

void MachLogAIControllerImpl::CLASS_INVARIANT
{
    INVARIANT( this != NULL );
}

ostream& operator <<( ostream& o, const MachLogAIControllerImpl& t )
{

    o << "MachLogAIControllerImpl " << (void*)&t << " start" << std::endl;
    o << "MachLogAIControllerImpl " << (void*)&t << " end" << std::endl;

    return o;
}

void perWrite( PerOstream& ostr, const MachLogAIControllerImpl& actorImpl )
{
	ostr << actorImpl.rules_;
	ostr << actorImpl.strategicProductionList_;
	ostr << actorImpl.constructionProductionList_;
	ostr << actorImpl.desiredMachineList_;
	ostr << actorImpl.checkForDynamicAllies_;
	ostr << actorImpl.nextAllyUpdateTime_;	
}

void perRead( PerIstream& istr, MachLogAIControllerImpl& actorImpl )
{
	istr >> actorImpl.rules_;
	istr >> actorImpl.strategicProductionList_;
	istr >> actorImpl.constructionProductionList_;
	istr >> actorImpl.desiredMachineList_;
	istr >> actorImpl.checkForDynamicAllies_;
	istr >> actorImpl.nextAllyUpdateTime_;	
	actorImpl.researchInterest_ = MachLogAIController::HARDWARE;
	// The tier travels in rules_ as a "?tier=<NAME>" suffix; a campaign AI's (and an old
	// save's) rules_ has none and it gets the original rules again.
	actorImpl.difficulty_ = MachLogAIDifficultyData::tierOfRules( actorImpl.rules_ );
	// Transient adaptive bookkeeping: reset on load, re-derived next review tick.
	actorImpl.nextEconomyReviewTime_ = 0.0;
	actorImpl.nextScoutReviewTime_ = 0.0;
	actorImpl.prevBMUs_ = 0;
	actorImpl.reservedBMUs_ = 0;
	actorImpl.nextMineReviewTime_ = 0.0;
	// The brain is created by MachLogAIController's perRead, which knows the controller.
	actorImpl.pBrain_ = NULL;
}

MachLogAIControllerImpl::MachLogAIControllerImpl( PerConstructor )
:	difficulty_( MachLog::AI_DIFFICULTY_ORIGINAL ),
    nextEconomyReviewTime_( 0.0 ),
    nextScoutReviewTime_( 0.0 ),
    prevBMUs_( 0 ),
    reservedBMUs_( 0 ),
    nextMineReviewTime_( 0.0 ),
    pBrain_( NULL )
{
}

void perWrite( PerOstream& ostr, const MachLogAIStrategicProductionUnit& aiProdUnit )
{
	ostr << aiProdUnit.type_;
	ostr << aiProdUnit.number_;
	ostr << aiProdUnit.priority_;
}

void perRead( PerIstream& istr, MachLogAIStrategicProductionUnit& aiProdUnit )
{
	istr >> aiProdUnit.type_;
	istr >> aiProdUnit.number_;
	istr >> aiProdUnit.priority_;
}

MachLogAIStrategicProductionUnit::MachLogAIStrategicProductionUnit( PerConstructor )
{
}

/* End CNTRLAII.CPP *************************************************/

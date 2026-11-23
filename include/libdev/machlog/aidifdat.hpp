/*
 * A I D I F D A T . H P P
 * (c) Charybdis Limited, 1998. All Rights Reserved
 */

/*
    MachLogAIDifficultyData

    Singleton holding the editable, data-driven behaviour chart for the
    traditional (rules/heuristics) skirmish AI. Parsed once from
    data/ai_difficulty.dat at first use. Read-only after load, so it needs
    no persistence: every lockstep peer re-reads the same file and gets the
    same values, keeping AI decisions deterministic.
*/

#ifndef _MACHLOG_AIDIFDAT_HPP
#define _MACHLOG_AIDIFDAT_HPP

#include "base/base.hpp"
#include "ctl/vector.hpp"
#include "stdlib/string.hpp"
#include "machphys/machphys.hpp"
#include "machlog/machlog.hpp"

class MachLogAIDifficultyData
{
public:
    static MachLogAIDifficultyData& instance();

    enum MineralKnowledge { KNOW_SCOUTED, KNOW_CLUSTER, KNOW_ALL };
    enum IntelMode        { INTEL_CONTACT, INTEL_DELAYED, INTEL_FULL };
    enum CivilianCap      { CAP_LOOSE, CAP_ROUGH, CAP_TIGHT };

    struct TierParams
    {
        string           baseSpl_;
        int              econPercent_;        // ECON_MILITARY_SPLIT first value
        int              militaryPercent_;    // ECON_MILITARY_SPLIT second value
        double           budgetLookahead_;
        bool             subsidyCheat_;
        MineralKnowledge mineralKnowledge_;
        int              mineralPreseedPct_;
        int              priorityMines_;      // PRIORITY_MINES: mines built ahead of base buildings
        double           scoutInterval_;
        IntelMode        intelMode_;
        CivilianCap      civilianCap_;

        // Applied by MachLogAIController::readRules() to the map's own script.
        double           armyScale_;          // ARMY_SCALE: aggressor/administrator NUMBER counts
        double           carrierScale_;       // CARRIER_SCALE: resource carrier NUMBER counts
        double           attackDelayScale_;   // ATTACK_DELAY_SCALE: AI ATTACK DELAY
        bool             ignoreDo_;           // IGNORE_DO: attack squads reinforce forever
        bool             economyFirst_;       // ECONOMY_FIRST: priority floor for economy machines
        double           constructorScale_;   // CONSTRUCTOR_SCALE: level-1 CONSTRUCTOR NUMBER counts
        bool             brainAttackTiming_;  // ATTACK_TIMING BRAIN: attack squads ignore their DELAY

        // The commander brain's state machine (MachLogAIBrain).
        int              bootstrapMines_;
        int              bootstrapCarriers_;
        double           bootstrapTimeout_;
        int              productionFocus_;    // PRODUCTION_FOCUS: attack squads filled at once
        double           homeRadius_;         // HOME_RADIUS: "at home" is this near the pod
        int              waveSize_;
        int              waveGrowth_;
        int              waveMax_;
        int              waveMin_;
        double           firstAssaultNotBefore_;  // game seconds
        double           assaultWindow_;      // seconds the gate stays open per wave
        double           buildUpTimeout_;
        double           assaultMaxTime_;
        double           regroupFraction_;
        int              defendThreat_;
        double           defendRadius_;
        double           defendClearTime_;
        int              recoverBank_;
        int              economyReserve_;     // ECONOMY_RESERVE: bank kept for the economy until ore flows
        bool             recoverStipend_;     // RECOVER_STIPEND: economy items get 1 BMU when broke in RECOVER
        double           minStateTime_;
        MachLog::DefCon  assaultDefCon_;

        // Fighting smart (MachLogAIMatchups, MachLogAIIntel).
        double           attackAdvantage_;    // ATTACK_ADVANTAGE: wave strength x matchup advantage
                                              // needed, as a multiple of the target's army + defences
        double           defenceWeight_;      // DEFENCE_WEIGHT: the target's defence (turret) strength
                                              // counts x this in the advantage check and target choice
        double           attackTimeout_;      // ATTACK_TIMEOUT: seconds without a wave out after which
                                              // a forced wave skips the advantage check (0 = never)
        // FORCED_HOME_GUARD <fraction> <min> <threat>: what a forced wave leaves at home (0 0 0 = nothing).
        double           forcedGuardFraction_; // keep this share of the machines the forced wave would take
        int              forcedGuardMin_;      // ...and at least this many (the wave waits for WAVE_MIN + this)
        double           forcedGuardThreat_;   // ...and enough defenders that strength x matchup advantage
                                               // >= this x the largest hostile army (as the intel sees it)
        double           retreatRatio_;       // RETREAT_RATIO: a wave out recalls itself below this
                                              // multiple of the enemy strength near it (0 = never)
        double           counterLean_;        // COUNTER_LEAN: at most this fraction of attack-squad
                                              // machine requests may be swapped for a better counter
    };

    // One chart value as text, for the telemetry log's meta line.
    struct ParamEntry
    {
        string key_;
        string value_;
        bool   numeric_;
    };
    typedef ctl_vector< ParamEntry > ParamEntries;

    // AI_DIFFICULTY_ORIGINAL returns a fixed entry the chart cannot change: the original
    // game's AI rules (subsidy on, no map knowledge).
    const TierParams& params( MachLog::AIDifficulty ) const;

    // BASE_SPL value meaning "run the map's own script".
    static const char* mapScriptToken();

    // Every chart value of a tier, in chart order.
    void paramEntries( MachLog::AIDifficulty, ParamEntries* pEntries ) const;

    // "EASY", "MEDIUM", "HARD" or "ORIGINAL".
    static const char* tierName( MachLog::AIDifficulty );

    // A tiered AI's persisted rules string is "<script path>?tier=<NAME>"; an ORIGINAL AI's
    // is the plain path, as in the original game. These split it.
    static string rulesWithTier( const string& scriptPath, MachLog::AIDifficulty );
    static string scriptPathOfRules( const string& rules );
    static MachLog::AIDifficulty tierOfRules( const string& rules );

private:
    MachLogAIDifficultyData();
    ~MachLogAIDifficultyData();

    MachLogAIDifficultyData( const MachLogAIDifficultyData& );
    MachLogAIDifficultyData& operator =( const MachLogAIDifficultyData& );

    void readChart();

    TierParams                tiers_[ 4 ];   // indexed by MachLog::AIDifficulty
};

#endif

/* End AIDIFDAT.HPP *************************************************/

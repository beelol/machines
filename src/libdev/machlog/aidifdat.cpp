/*
 * A I D I F D A T . C P P
 * (c) Charybdis Limited, 1998. All Rights Reserved
 */

#include "machlog/aidifdat.hpp"

#include <memory>
#include <fstream>
#include <cstdlib>
#include <cctype>
#include <cstdio>
#include <cstring>

#include "utility/linetok.hpp"
#include "system/pathname.hpp"
#include "system/metafile.hpp"
#include "system/metaistr.hpp"

#include "machlog/scenario.hpp"

// Code defaults for the keys that drive script modifiers and the commander brain: the MEDIUM
// column of the chart, so a missing line behaves like Medium.
static void setMediumDefaults( MachLogAIDifficultyData::TierParams* pT )
{
    pT->armyScale_          = 1.0;
    pT->carrierScale_       = 1.0;
    pT->attackDelayScale_   = 1.0;
    pT->ignoreDo_           = true;
    pT->economyFirst_       = true;
    // Not Medium's 1.5: a missing line leaves the script's constructors as they are.
    pT->constructorScale_   = 1.0;
    pT->brainAttackTiming_  = true;
    pT->bootstrapMines_     = 2;
    pT->bootstrapCarriers_  = 2;
    pT->bootstrapTimeout_   = 300.0;
    pT->productionFocus_    = 2;
    pT->homeRadius_         = 400.0;
    pT->waveSize_           = 6;
    pT->waveGrowth_         = 2;
    pT->waveMax_            = 20;
    pT->waveMin_            = 3;
    pT->firstAssaultNotBefore_ = 300.0;
    pT->assaultWindow_      = 45.0;
    pT->buildUpTimeout_     = 360.0;
    pT->assaultMaxTime_     = 360.0;
    pT->regroupFraction_    = 0.3;
    pT->defendThreat_       = 3;
    pT->defendRadius_       = 250.0;
    pT->defendClearTime_    = 30.0;
    pT->recoverBank_        = 30;
    pT->economyReserve_     = 250;
    pT->recoverStipend_     = true;
    pT->minStateTime_       = 20.0;
    pT->assaultDefCon_      = MachLog::DEFCON_NORMAL;
    pT->attackAdvantage_    = 1.0;
    pT->defenceWeight_      = 0.6;
    pT->attackTimeout_      = 600.0;
    pT->forcedGuardFraction_ = 0.0;
    pT->forcedGuardMin_     = 0;
    pT->forcedGuardThreat_  = 0.0;
    pT->retreatRatio_       = 0.5;
    pT->counterLean_        = 0.3;
}

//static
MachLogAIDifficultyData& MachLogAIDifficultyData::instance()
{
    static MachLogAIDifficultyData instance_;
    return instance_;
}

MachLogAIDifficultyData::MachLogAIDifficultyData()
{
    // Sensible defaults in case a tier block is missing from the chart.
    for( size_t i = 0; i != 3; ++i )
    {
        tiers_[ i ].baseSpl_          = mapScriptToken();
        tiers_[ i ].econPercent_      = 55;
        tiers_[ i ].militaryPercent_  = 45;
        tiers_[ i ].budgetLookahead_  = 0.0;
        tiers_[ i ].subsidyCheat_     = ( i == MachLog::AI_DIFFICULTY_EASY );
        tiers_[ i ].mineralKnowledge_ = KNOW_SCOUTED;
        tiers_[ i ].mineralPreseedPct_= 0;
        tiers_[ i ].priorityMines_    = 2;
        tiers_[ i ].scoutInterval_    = 60.0;
        tiers_[ i ].intelMode_        = INTEL_CONTACT;
        tiers_[ i ].civilianCap_      = CAP_LOOSE;
        setMediumDefaults( &tiers_[ i ] );
    }

    // The original game's rules. Set once here and never touched by readChart(),
    // whose tierIndex() only knows the three real tiers.
    TierParams& original = tiers_[ MachLog::AI_DIFFICULTY_ORIGINAL ];
    original.baseSpl_           = "";
    original.econPercent_       = 55;
    original.militaryPercent_   = 45;
    original.budgetLookahead_   = 0.0;
    original.subsidyCheat_      = true;
    original.mineralKnowledge_  = KNOW_SCOUTED;
    original.mineralPreseedPct_ = 0;
    original.priorityMines_     = 0;
    original.scoutInterval_     = 60.0;
    original.intelMode_         = INTEL_CONTACT;
    original.civilianCap_       = CAP_LOOSE;
    // ORIGINAL has no brain and no script modifiers (readRules only applies them to tiers),
    // so these are never read; neutral values keep the entry self-consistent.
    setMediumDefaults( &original );
    original.economyFirst_      = false;
    original.recoverStipend_    = false;
    original.attackAdvantage_   = 0.0;
    original.defenceWeight_     = 1.0;
    original.attackTimeout_     = 0.0;
    original.forcedGuardFraction_ = 0.0;
    original.forcedGuardMin_    = 0;
    original.forcedGuardThreat_ = 0.0;
    original.retreatRatio_      = 0.0;
    original.counterLean_       = 0.0;

    readChart();
}

MachLogAIDifficultyData::~MachLogAIDifficultyData()
{
}

static int tierIndex( const string& name )
{
    if( name == "EASY" )   return MachLog::AI_DIFFICULTY_EASY;
    if( name == "MEDIUM" ) return MachLog::AI_DIFFICULTY_MEDIUM;
    if( name == "HARD" )   return MachLog::AI_DIFFICULTY_HARD;
    return -1;
}

static MachLogAIDifficultyData::MineralKnowledge parseKnowledge( const string& s )
{
    if( s == "ALL" )     return MachLogAIDifficultyData::KNOW_ALL;
    if( s == "CLUSTER" ) return MachLogAIDifficultyData::KNOW_CLUSTER;
    return MachLogAIDifficultyData::KNOW_SCOUTED;
}

static MachLogAIDifficultyData::IntelMode parseIntel( const string& s )
{
    if( s == "FULL" )    return MachLogAIDifficultyData::INTEL_FULL;
    if( s == "DELAYED" ) return MachLogAIDifficultyData::INTEL_DELAYED;
    return MachLogAIDifficultyData::INTEL_CONTACT;
}

static MachLogAIDifficultyData::CivilianCap parseCap( const string& s )
{
    if( s == "TIGHT" ) return MachLogAIDifficultyData::CAP_TIGHT;
    if( s == "ROUGH" ) return MachLogAIDifficultyData::CAP_ROUGH;
    return MachLogAIDifficultyData::CAP_LOOSE;
}

static MachLog::DefCon parseDefCon( const string& s )
{
    if( s == "HIGH" ) return MachLog::DEFCON_HIGH;
    if( s == "LOW" )  return MachLog::DEFCON_LOW;
    return MachLog::DEFCON_NORMAL;
}

static const char* defConName( MachLog::DefCon d )
{
    if( d == MachLog::DEFCON_HIGH ) return "HIGH";
    if( d == MachLog::DEFCON_LOW )  return "LOW";
    return "NORMAL";
}

void MachLogAIDifficultyData::readChart()
{
    // MACH_AI_CHART=<path> reads another chart instead, so parallel test matches can each
    // run their own tuning. Taken as given (absolute paths work), never from the meta file.
    const char* pOverride = getenv( "MACH_AI_CHART" );
    const bool overridden = pOverride != NULL and pOverride[ 0 ] != '\0';
    SysPathName pathName( overridden ? pOverride : "data/ai_difficulty.dat" );

    SysMetaFile metaFile( "mach1.met" );
    std::auto_ptr< std::istream > pIstream;

    if( overridden )
    {
        ASSERT_FILE_EXISTS( pOverride );
        pIstream = std::auto_ptr< std::istream >(
            _NEW( std::ifstream( pOverride, std::ios::in ) ) );
    }
    else if( SysMetaFile::useMetaFile() && metaFile.hasFile( pathName ) )
        pIstream = std::auto_ptr< std::istream >(
            _NEW( SysMetaFileIstream( metaFile, pathName, std::ios::in ) ) );
    else
    {
        ASSERT_FILE_EXISTS( pathName.c_str() );
        pIstream = std::auto_ptr< std::istream >(
            _NEW( std::ifstream( pathName.c_str(), std::ios::in ) ) );
    }

    UtlLineTokeniser parser( *pIstream, pathName );

    int    currentTier   = -1;    // index into tiers_ while inside a DIFFICULTY block

    while( not parser.finished() )
    {
        const size_t lineSize = parser.tokens().size();
        if( lineSize > 0 )
        {
            const string& tok0 = parser.tokens()[ 0 ];

            if( tok0 == "DIFFICULTY" and lineSize >= 2 )
            {
                currentTier = tierIndex( parser.tokens()[ 1 ] );
            }
            else if( tok0 == "END" and lineSize >= 2 and parser.tokens()[ 1 ] == "DIFFICULTY" )
            {
                currentTier = -1;
            }
            else if( currentTier != -1 )
            {
                TierParams& t = tiers_[ currentTier ];
                if( tok0 == "BASE_SPL" and lineSize >= 2 )
                    t.baseSpl_ = parser.tokens()[ 1 ];
                else if( tok0 == "ECON_MILITARY_SPLIT" and lineSize >= 3 )
                {
                    t.econPercent_     = atol( parser.tokens()[ 1 ].c_str() );
                    t.militaryPercent_ = atol( parser.tokens()[ 2 ].c_str() );
                }
                else if( tok0 == "BUDGET_LOOKAHEAD" and lineSize >= 2 )
                    t.budgetLookahead_ = atof( parser.tokens()[ 1 ].c_str() );
                else if( tok0 == "SUBSIDY_CHEAT" and lineSize >= 2 )
                    t.subsidyCheat_ = ( parser.tokens()[ 1 ] == "ON" );
                else if( tok0 == "MINERAL_KNOWLEDGE" and lineSize >= 2 )
                    t.mineralKnowledge_ = parseKnowledge( parser.tokens()[ 1 ] );
                else if( tok0 == "MINERAL_PRESEED_PCT" and lineSize >= 2 )
                    t.mineralPreseedPct_ = atol( parser.tokens()[ 1 ].c_str() );
                else if( tok0 == "PRIORITY_MINES" and lineSize >= 2 )
                    t.priorityMines_ = atol( parser.tokens()[ 1 ].c_str() );
                else if( tok0 == "SCOUT_INTERVAL" and lineSize >= 2 )
                    t.scoutInterval_ = atof( parser.tokens()[ 1 ].c_str() );
                else if( tok0 == "INTEL_MODE" and lineSize >= 2 )
                    t.intelMode_ = parseIntel( parser.tokens()[ 1 ] );
                else if( tok0 == "CIVILIAN_CAP" and lineSize >= 2 )
                    t.civilianCap_ = parseCap( parser.tokens()[ 1 ] );
                else if( tok0 == "FORCED_HOME_GUARD" and lineSize >= 2 )
                {
                    const double fraction = atof( parser.tokens()[ 1 ].c_str() );
                    t.forcedGuardFraction_ = fraction < 0.0 ? 0.0 : ( fraction > 1.0 ? 1.0 : fraction );
                    const int minimum = lineSize >= 3 ? atol( parser.tokens()[ 2 ].c_str() ) : 0;
                    t.forcedGuardMin_ = minimum < 0 ? 0 : minimum;
                    const double threat = lineSize >= 4 ? atof( parser.tokens()[ 3 ].c_str() ) : 0.0;
                    t.forcedGuardThreat_ = threat < 0.0 ? 0.0 : threat;
                }
                else if( lineSize >= 2 )
                {
                    const string& v = parser.tokens()[ 1 ];
                    const double  d = atof( v.c_str() );
                    const int     n = atol( v.c_str() );
                    if( tok0 == "ARMY_SCALE" )              t.armyScale_ = d;
                    else if( tok0 == "CARRIER_SCALE" )      t.carrierScale_ = d;
                    else if( tok0 == "ATTACK_DELAY_SCALE" ) t.attackDelayScale_ = d;
                    else if( tok0 == "IGNORE_DO" )          t.ignoreDo_ = ( v == "YES" );
                    else if( tok0 == "ECONOMY_FIRST" )      t.economyFirst_ = ( v == "YES" );
                    else if( tok0 == "CONSTRUCTOR_SCALE" )  t.constructorScale_ = d;
                    else if( tok0 == "ATTACK_TIMING" )      t.brainAttackTiming_ = ( v != "SCRIPT" );
                    else if( tok0 == "PRODUCTION_FOCUS" )   t.productionFocus_ = n;
                    else if( tok0 == "BOOTSTRAP_MINES" )    t.bootstrapMines_ = n;
                    else if( tok0 == "BOOTSTRAP_CARRIERS" ) t.bootstrapCarriers_ = n;
                    else if( tok0 == "BOOTSTRAP_TIMEOUT" )  t.bootstrapTimeout_ = d;
                    else if( tok0 == "HOME_RADIUS" )        t.homeRadius_ = d;
                    else if( tok0 == "WAVE_SIZE" )          t.waveSize_ = n;
                    else if( tok0 == "WAVE_GROWTH" )        t.waveGrowth_ = n;
                    else if( tok0 == "WAVE_MAX" )           t.waveMax_ = n;
                    else if( tok0 == "WAVE_MIN" )           t.waveMin_ = n;
                    else if( tok0 == "FIRST_ASSAULT_NOT_BEFORE" ) t.firstAssaultNotBefore_ = d;
                    else if( tok0 == "ASSAULT_WINDOW" )     t.assaultWindow_ = d;
                    else if( tok0 == "BUILD_UP_TIMEOUT" )   t.buildUpTimeout_ = d;
                    else if( tok0 == "ASSAULT_MAX_TIME" )   t.assaultMaxTime_ = d;
                    else if( tok0 == "REGROUP_FRACTION" )   t.regroupFraction_ = d;
                    else if( tok0 == "DEFEND_THREAT" )      t.defendThreat_ = n;
                    else if( tok0 == "DEFEND_RADIUS" )      t.defendRadius_ = d;
                    else if( tok0 == "DEFEND_CLEAR_TIME" )  t.defendClearTime_ = d;
                    else if( tok0 == "RECOVER_BANK" )       t.recoverBank_ = n;
                    else if( tok0 == "ECONOMY_RESERVE" )    t.economyReserve_ = n;
                    else if( tok0 == "RECOVER_STIPEND" )    t.recoverStipend_ = ( v == "ON" );
                    else if( tok0 == "MIN_STATE_TIME" )     t.minStateTime_ = d;
                    else if( tok0 == "ASSAULT_DEFCON" )     t.assaultDefCon_ = parseDefCon( v );
                    else if( tok0 == "ATTACK_ADVANTAGE" )   t.attackAdvantage_ = d;
                    else if( tok0 == "DEFENCE_WEIGHT" )     t.defenceWeight_ = d < 0.0 ? 0.0 : d;
                    else if( tok0 == "ATTACK_TIMEOUT" )     t.attackTimeout_ = d < 0.0 ? 0.0 : d;
                    else if( tok0 == "RETREAT_RATIO" )      t.retreatRatio_ = d;
                    else if( tok0 == "COUNTER_LEAN" )       t.counterLean_ = d < 0.0 ? 0.0 : ( d > 1.0 ? 1.0 : d );
                }
            }
        }
        parser.parseNextLine();
    }
}

const MachLogAIDifficultyData::TierParams& MachLogAIDifficultyData::params( MachLog::AIDifficulty difficulty ) const
{
    PRE( difficulty <= MachLog::AI_DIFFICULTY_ORIGINAL );
    return tiers_[ difficulty ];
}

//static
const char* MachLogAIDifficultyData::mapScriptToken()
{
    return "MAP";
}

//static
const char* MachLogAIDifficultyData::tierName( MachLog::AIDifficulty difficulty )
{
    switch( difficulty )
    {
        case MachLog::AI_DIFFICULTY_EASY:   return "EASY";
        case MachLog::AI_DIFFICULTY_MEDIUM: return "MEDIUM";
        case MachLog::AI_DIFFICULTY_HARD:   return "HARD";
        default:                            return "ORIGINAL";
    }
}

static const char* tierSuffixMarker()
{
    return "?tier=";
}

//static
string MachLogAIDifficultyData::rulesWithTier( const string& scriptPath, MachLog::AIDifficulty difficulty )
{
    // ORIGINAL keeps the bare path, so its save data is byte-for-byte the original game's.
    if( difficulty == MachLog::AI_DIFFICULTY_ORIGINAL )
        return scriptPath;
    string result( scriptPath );
    result += tierSuffixMarker();
    result += tierName( difficulty );
    return result;
}

//static
string MachLogAIDifficultyData::scriptPathOfRules( const string& rules )
{
    const size_t at = rules.find( tierSuffixMarker() );
    if( at == string::npos )
        return rules;
    return rules.substr( 0, at );
}

//static
MachLog::AIDifficulty MachLogAIDifficultyData::tierOfRules( const string& rules )
{
    const size_t at = rules.find( tierSuffixMarker() );
    if( at == string::npos )
        return MachLog::AI_DIFFICULTY_ORIGINAL;
    const int index = tierIndex( rules.substr( at + strlen( tierSuffixMarker() ) ) );
    if( index == -1 )
        return MachLog::AI_DIFFICULTY_ORIGINAL;
    return _STATIC_CAST( MachLog::AIDifficulty, index );
}

static void addEntry( MachLogAIDifficultyData::ParamEntries* pEntries, const char* key, const string& value, bool numeric )
{
    MachLogAIDifficultyData::ParamEntry entry;
    entry.key_     = key;
    entry.value_   = value;
    entry.numeric_ = numeric;
    pEntries->push_back( entry );
}

static string numberText( double value )
{
    char buffer[ 32 ];
    snprintf( buffer, sizeof( buffer ), "%g", value );
    return buffer;
}

void MachLogAIDifficultyData::paramEntries( MachLog::AIDifficulty difficulty, ParamEntries* pEntries ) const
{
    PRE( pEntries != NULL );
    const TierParams& t = params( difficulty );
    const char* knowledge[] = { "SCOUTED", "CLUSTER", "ALL" };
    const char* intel[]     = { "CONTACT", "DELAYED", "FULL" };
    const char* cap[]       = { "LOOSE", "ROUGH", "TIGHT" };

    addEntry( pEntries, "BASE_SPL", t.baseSpl_, false );
    addEntry( pEntries, "ECON_PERCENT", numberText( t.econPercent_ ), true );
    addEntry( pEntries, "MILITARY_PERCENT", numberText( t.militaryPercent_ ), true );
    addEntry( pEntries, "BUDGET_LOOKAHEAD", numberText( t.budgetLookahead_ ), true );
    addEntry( pEntries, "SUBSIDY_CHEAT", t.subsidyCheat_ ? "ON" : "OFF", false );
    addEntry( pEntries, "MINERAL_KNOWLEDGE", knowledge[ t.mineralKnowledge_ ], false );
    addEntry( pEntries, "MINERAL_PRESEED_PCT", numberText( t.mineralPreseedPct_ ), true );
    addEntry( pEntries, "PRIORITY_MINES", numberText( t.priorityMines_ ), true );
    addEntry( pEntries, "SCOUT_INTERVAL", numberText( t.scoutInterval_ ), true );
    addEntry( pEntries, "INTEL_MODE", intel[ t.intelMode_ ], false );
    addEntry( pEntries, "CIVILIAN_CAP", cap[ t.civilianCap_ ], false );
    addEntry( pEntries, "ARMY_SCALE", numberText( t.armyScale_ ), true );
    addEntry( pEntries, "CARRIER_SCALE", numberText( t.carrierScale_ ), true );
    addEntry( pEntries, "ATTACK_DELAY_SCALE", numberText( t.attackDelayScale_ ), true );
    addEntry( pEntries, "IGNORE_DO", t.ignoreDo_ ? "YES" : "NO", false );
    addEntry( pEntries, "ECONOMY_FIRST", t.economyFirst_ ? "YES" : "NO", false );
    addEntry( pEntries, "CONSTRUCTOR_SCALE", numberText( t.constructorScale_ ), true );
    addEntry( pEntries, "ATTACK_TIMING", t.brainAttackTiming_ ? "BRAIN" : "SCRIPT", false );
    addEntry( pEntries, "PRODUCTION_FOCUS", numberText( t.productionFocus_ ), true );
    addEntry( pEntries, "BOOTSTRAP_MINES", numberText( t.bootstrapMines_ ), true );
    addEntry( pEntries, "BOOTSTRAP_CARRIERS", numberText( t.bootstrapCarriers_ ), true );
    addEntry( pEntries, "BOOTSTRAP_TIMEOUT", numberText( t.bootstrapTimeout_ ), true );
    addEntry( pEntries, "HOME_RADIUS", numberText( t.homeRadius_ ), true );
    addEntry( pEntries, "WAVE_SIZE", numberText( t.waveSize_ ), true );
    addEntry( pEntries, "WAVE_GROWTH", numberText( t.waveGrowth_ ), true );
    addEntry( pEntries, "WAVE_MAX", numberText( t.waveMax_ ), true );
    addEntry( pEntries, "WAVE_MIN", numberText( t.waveMin_ ), true );
    addEntry( pEntries, "FIRST_ASSAULT_NOT_BEFORE", numberText( t.firstAssaultNotBefore_ ), true );
    addEntry( pEntries, "ASSAULT_WINDOW", numberText( t.assaultWindow_ ), true );
    addEntry( pEntries, "BUILD_UP_TIMEOUT", numberText( t.buildUpTimeout_ ), true );
    addEntry( pEntries, "ASSAULT_MAX_TIME", numberText( t.assaultMaxTime_ ), true );
    addEntry( pEntries, "REGROUP_FRACTION", numberText( t.regroupFraction_ ), true );
    addEntry( pEntries, "DEFEND_THREAT", numberText( t.defendThreat_ ), true );
    addEntry( pEntries, "DEFEND_RADIUS", numberText( t.defendRadius_ ), true );
    addEntry( pEntries, "DEFEND_CLEAR_TIME", numberText( t.defendClearTime_ ), true );
    addEntry( pEntries, "RECOVER_BANK", numberText( t.recoverBank_ ), true );
    addEntry( pEntries, "ECONOMY_RESERVE", numberText( t.economyReserve_ ), true );
    addEntry( pEntries, "RECOVER_STIPEND", t.recoverStipend_ ? "ON" : "OFF", false );
    addEntry( pEntries, "MIN_STATE_TIME", numberText( t.minStateTime_ ), true );
    addEntry( pEntries, "ASSAULT_DEFCON", defConName( t.assaultDefCon_ ), false );
    addEntry( pEntries, "ATTACK_ADVANTAGE", numberText( t.attackAdvantage_ ), true );
    addEntry( pEntries, "DEFENCE_WEIGHT", numberText( t.defenceWeight_ ), true );
    addEntry( pEntries, "ATTACK_TIMEOUT", numberText( t.attackTimeout_ ), true );
    addEntry( pEntries, "FORCED_HOME_GUARD_FRACTION", numberText( t.forcedGuardFraction_ ), true );
    addEntry( pEntries, "FORCED_HOME_GUARD_MIN", numberText( t.forcedGuardMin_ ), true );
    addEntry( pEntries, "FORCED_HOME_GUARD_THREAT", numberText( t.forcedGuardThreat_ ), true );
    addEntry( pEntries, "RETREAT_RATIO", numberText( t.retreatRatio_ ), true );
    addEntry( pEntries, "COUNTER_LEAN", numberText( t.counterLean_ ), true );
}

/* End AIDIFDAT.CPP ************************************************/

// Copyright (c) rAthena Dev Teams - Licensed under GNU GPL
// For more information, see LICENCE in the main folder

#include "concentration.hpp"

#include "../../party.hpp"
#include "../../pc.hpp"
#include "../../map.hpp"

SkillConcentration::SkillConcentration() : SkillImpl(AC_CONCENTRATION)
{
}

void SkillConcentration::castendNoDamageId(block_list *src, block_list *target, uint16 skill_lv, t_tick tick, int32& flag) const
{
	map_session_data* sd = BL_CAST(BL_PC, src);
	sc_type type = skill_get_sc(getSkillId());

	int32 splash = skill_get_splash(getSkillId(), skill_lv);

	if (!(flag & 1))
		skill_reveal_trap_inarea(src, splash, src->x, src->y);

	if (sd == nullptr || sd->status.party_id == 0 || (flag & 1)) {
		clif_skill_nodamage(target, *target, getSkillId(), skill_lv, sc_start(src, target, type, 100, skill_lv, skill_get_time(getSkillId(), skill_lv)));
	} else {
		party_foreachsamemap(skill_area_sub, sd, splash, src, getSkillId(), skill_lv, tick, flag | BCT_PARTY | 1, skill_castend_nodamage_id);
	}
}

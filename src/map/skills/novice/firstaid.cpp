// Copyright (c) rAthena Dev Teams - Licensed under GNU GPL
// For more information, see LICENCE in the main folder

#include "firstaid.hpp"

#include "map/atcommand.hpp"
#include "map/clif.hpp"
#include "map/mob.hpp"
#include "map/status.hpp"

SkillFirstAid::SkillFirstAid() : SkillImpl(NV_FIRSTAID) {
}

void SkillFirstAid::castendNoDamageId(block_list* src, block_list* target, uint16 skill_lv, t_tick tick, int32& flag) const {
	clif_skill_nodamage(src, *target, getSkillId(), 5);
	status_heal(target, 5, 0, 0);

	map_session_data* sd = BL_CAST(BL_PC, src);

	if (sd == nullptr)
		return;

	char mobinfo_command[CHAT_SIZE_MAX];
	const char* command;

	if (target->type == BL_MOB) {
		mob_data* md = BL_CAST(BL_MOB, target);
		snprintf(mobinfo_command, sizeof(mobinfo_command), "@mi %u", static_cast<unsigned int>(md->mob_id));
		command = mobinfo_command;
	} else if (src == target) {
		command = "@identifyall";
	} else {
		return;
	}

	if (!is_atcommand(sd->fd, sd, command, 0))
		ShowWarning("SkillFirstAid: failed to execute command '%s'\n", command);
}

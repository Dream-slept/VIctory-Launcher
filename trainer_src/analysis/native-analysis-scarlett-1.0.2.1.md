Scarlett 1.0.2.1 Native hash-to-handler analysis

Target image game_scarlett_master.exe, image base 0x140000000, SHA-256 E95020B2FA4A721DB3DF59FDECF75621730AC559D8835252F6C3B658D5A08993.

Extraction and matching

· IDA Pro 9.4 loaded the Xbox Scarlett image and identified its .pdata exception directory.
· The extractor scans each runtime-function stub in .text for the dispatcher hash-branch pattern used by this project. It resolves the branch target and reads the immediate 64-bit Native hash.
· Extracted 6818 unique handler hashes. Matched 6645 (97.46 percent) to the public GTA VI Native DB snapshot downloaded 2026-11-28. 173 extracted handlers have no row in that database.
· The Native DB contains 6649 rows. 4 database hashes did not appear in this image extracted handler set.
· Matched rows comprise 20 confirmed, 87 likely, 122 guessed, and 6416 unnamed entries in the source database. These labels are source metadata. The source lists PS5 handler RVAs, so its confidence labels do not independently verify Xbox behavior or the Xbox signature.
· 111 matched entries have a descriptive name. The other rows are unnamed hashes. See native-handlers-scarlett-1.0.2.1.tsv for the complete hash-to-handler table.

Handler addresses

image_rva is the location within this exact image. handler_va_at_ida_imagebase equals 0x140000000 + image_rva and is not a runtime address after ASLR relocation. hash_literal_va is the branch-target immediate inspected by the extractor. A Native handler is a dispatch stub, not the high-level implementation body.

Useful named Native candidates

Names, signatures, and confidence below come from the public Native database. Prioritize confirmed rows during investigation, then validate each Xbox hash, argument width, return layout, and in-game effect individually.

Hash，Xbox handler RVA，Name，Source confidence，Parameters，Return

0x18DF83E9A16B15F6：0x03C06F90，DELETE_ENTITY，likely，Entity p0，void
0x2142081B5B71B7FE：0x03C12A50，FREEZE_ENTITY_POSITION，likely，Entity p0, BOOL freeze，void
0x0F04157E0D2A0329：0x03C0F450，GET_DISTANCE_ENTITY_TO_COORD，guess，Entity p0, Vector3 p1, Any p2，Any
0x6C660BB25792A0F9：0x03C09D00，GET_ENTITY_COORDS，confirmed，Entity p0, BOOL alive，Vector3
0x91D0AAF83DCF226A：0x03C09ED0，GET_ENTITY_HEADING，likely，Entity p0，Any
0x3CD34B701F635079：0x03C0A7B0，GET_ENTITY_ROTATION，likely，Entity p0, int rotOrder，Vector3
0x5ACC207E04945AEF：0x03C0A900，GET_ENTITY_SPEED，likely，Entity p0，Any
0x95BE623A0D24F67E：0x03C0A880，GET_ENTITY_SPEED_VECTOR，likely，Entity p0, BOOL relative，Vector3
0x3BF3E1677C6F8AE2：0x03C17470，SET_ENTITY_COLLISION，guess，Entity p0, BOOL toggle, BOOL keepPhysics，void
0x3BD903475A3C78C9：0x03C14370，SET_ENTITY_INVINCIBLE，confirmed，Entity p0, BOOL toggle，void
0x0121BBE16337CEB2：0x03C14D00，SET_ENTITY_ROTATION，confirmed，Entity p0, Vector3 rot, int order, BOOL p3，void
0x91692E90E3664484：0x03C14F10，SET_ENTITY_VELOCITY，likely，Entity p0, Vector3 velocity，void
0x7CD027BC15860A21：0x03C08000，SET_ENTITY_VISIBLE，guess，Entity p0, BOOL toggle, BOOL unk，void
0x0BE8DEC0405B71D0：0x04C12EB0，DOES_OBJECT_OF_TYPE_EXIST_AT_COORDS，likely，Vector3 pos, float radius, Hash model, BOOL p3，Any
0xC3A8018F37C83A00：0x04BC8DC0，CREATE_PED，likely，Hash modelu64, Vector3 pos, float heading, Any p3，Entity
0xBF1794B1E83F8039：0x04BCBF70，GET_PED_BONE_COORDS，guess，Entity ped, int boneId, Vector3 offset，Vector3
0x49EC11AA34BD501D：0x04BCD340，GET_PED_MAX_HEALTH，likely，Entity ped，Any
0xE5D157829F6B52FE：0x04BF5050，GET_VEHICLE_PED_IS_IN，likely，Entity ped, BOOL includeLast，Entity
0x3F1794613C2B48AB：0x04BC75B0，SET_ENTITY_HEALTH，likely，Entity ped, float health，Any
0x0AB768C90340657C：0x044FCEA0，CHANGE_PLAYER_PED，confirmed，Any player, Entity ped, BOOL p2, BOOL p3, BOOL p4，BOOL
0x2DFE46C8D8A0DAA1：0x045013E0，GET_PLAYER_PED，confirmed，int player，Entity
0xF6740262543ACD06：0x03E885A0，GET_PLAYER_WANTED_LEVEL，likely，Entity ped，Any
0x6471F11FF69D8A77：0x04504480，PLAYER_PED_ID，confirmed，Entity
0x3CDC5451252F7504：0x03E90FF0，SET_PLAYER_INVINCIBLE，confirmed，Entity ped, BOOL p1，void
0x76DA47ADCB9CF589：0x03E90490，SET_PLAYER_INVINCIBLE_BUT_HAS_REACTIONS，guess，Entity ped, BOOL p1，void
0x88C97E5E37D82C5F：0x03E91DB0，SET_PLAYER_WANTED_LEVEL，confirmed，Entity ped, int level，void
0x8D3BF9249A7145EE：0x04461000，HAS_MODEL_LOADED，likely，Hash model，Any
0x9DB903CF05D701C5：0x04461060，REQUEST_MODEL，likely，Hash model，void
0x45C3A922203A309E：0x04BF78C0，TASK_WARP_PED_INTO_VEHICLE，likely，Entity veh, Entity ped, int seat，Any
0x011502588BA7C4E6：0x04A83EA0，GET_PED_IN_VEHICLE_SEAT，likely，Entity veh, int seat，Entity
0xEE3A097B6582F6EB：0x04BFA240，SET_PED_INTO_VEHICLE，confirmed，Entity ped, Entity veh, int seat，void
0x3465D18749B305EB：0x04A93160，SET_VEHICLE_ENGINE_ON，confirmed，Entity veh, BOOL on, BOOL instantly, BOOL disableAutoStart，void
0x562E51A9867EED7D：0x04A93300，SET_VEHICLE_FIXED，confirmed，Entity veh，void

Health and position

The health names in the original public database below are superseded by the integer health Native entries recorded in the November 30 audit at the end of this document.

· GET_ENTITY_COORDS, hash 0x6C660BB25792A0F9, is marked confirmed in the source DB and has an extracted Xbox handler at RVA 0x03C09D00. Its database signature is Entity, BOOL returning Vector3. It is a concrete candidate for native.invoke once the Vector3 return layout is verified.
· The database has SET_ENTITY_HEALTH, hash 0x3F1794613C2B48AB, at Xbox handler RVA 0x04BC75B0. It is marked likely and has signature Entity, float. It does not contain a named GET_ENTITY_HEALTH row. GET_PED_MAX_HEALTH, hash 0x49EC11AA34BD501D at RVA 0x04BCD340, is also marked likely.
· Classes.hpp declares CPlayerPedSaveStructure.Position at +0x10 and fHealth at +0x24. This is a packed save structure. These member offsets do not establish a live runtime Ped address or show that the same layout is embedded in the runtime entity object.
· GET_PLAYER_PED, hash 0x2DFE46C8D8A0DAA1, has an extracted handler at RVA 0x045013E0. Its stub dispatches the Native and does not reveal the live Ped structure layout.

Namespace coverage

Namespace，Extracted hashes

UNKNOWN：6416
ENTITY：41
PLAYER：32
WORLD：31
VEHICLE：30
PED：21
CLOCK：17
STREAMING：12
MISC (WEATHER)：9
INVENTORY：8
TASK：5
WEAPON：5
MISC (STRING/ID)：4
OBJECT：3
RENDER：2
MISC：2
HUD：2
SHOP：2
CAMERA：2
HUD/APP：1

Sources

· Target image: local game_scarlett_master.exe dump, SHA-256 recorded above.
· SDK layout: user-provided SDK Dump 1.0.2.1, generated by gta-vi-dumper.
· Public Native names and signatures: [OnlyMoisties/gta6-native-db](https://github.com/OnlyMoisties/gta6-native-db), snapshot downloaded 2026-11-28.

Decompiled paths worth following

These observations come from Hex-Rays decompilation of the matching Xbox image. They describe the current build and should be treated as reverse-engineering leads until checked in a live process.

Player Ped resolution

· The GET_PLAYER_PED stub reads the player argument byte and calls a GUID construction path. For player index 0, helper sub_1404B0330 returns the global at VA 0x14AB56E38 (RVA 0x0AB56E38). Other indices return null in that helper.
· The returned value is a 16-byte GUID/Entity identifier, not a direct Ped pointer. It is passed through an entity/GUID conversion path before Native output.
· This explains why the Lua API returns a { low, high } pair. It does not expose the runtime Ped object's address.

Entity coordinates

· GET_ENTITY_COORDS routes the Entity identifier through a resolver and transform provider. It reads 16 bytes at transform +0x70, then converts the packed representation to a Vector3.
· The transform provider checks entity state at +0x30. For one state and a false alive argument it can substitute a transform found from the handle at entity +0x9C.
· The +0x70 data is not three directly stored floats. A helper uses packed integer unpacking and float conversion. A raw three-float read at this offset would be incorrect.
· This path makes GET_ENTITY_COORDS a better starting point for obtaining position than guessing a world-coordinate offset. The exact Vector3 return layout still needs live Native-call verification.

Health component

· SET_ENTITY_HEALTH and GET_PED_MAX_HEALTH both resolve the handle at entity +0x9C through the health-component pool.
· The pool resolver validates a typed handle, indexes a lookup table, and computes an object address from a dynamic pool base plus a dynamic stride. Relevant globals are near RVAs 0x0ABBEED8 and 0x0ABBEEE8. Their pointer and table values are runtime state, not fixed object addresses.
· The GET_PED_MAX_HEALTH path reads a float at health-component +0x50 after resolving that pool entry. The Native DB calls this Native GET_PED_MAX_HEALTH. The field interpretation follows the Native mapping and still needs live validation.
· SET_ENTITY_HEALTH calls a health-component update path rather than writing one float directly. The decompilation shows related values at health-component offsets +0x38, +0x40, +0x58, +0x70, +0x74, and +0x98 across helper paths. These are not yet individually assigned semantics.
· The SDK's CPlayerPedSaveStructure::fHealth at +0x24 remains a save-structure member. It is separate evidence and must not be substituted for the runtime component field above.

Current conclusions

There is a concrete runtime route from player index 0 to an Entity GUID, and from an Entity GUID to transform and health components. The component pools are dynamic, so the RVA list identifies global tables or descriptors only. No fully validated, stand-alone player health address or complete Entity structure layout has been established.

Map waypoint and teleport investigation

· The matched Native database has no named Native containing WAYPOINT, GPS, or BLIP, and no named coordinate-setting Native. GET_ENTITY_COORDS is present and gives a confirmed coordinate-read candidate, but it only reads an Entity position.
· The commonly known GTA V SET_ENTITY_COORDS hash 0x06843DA7060A026B is not present in this Xbox image's extracted handler table. Do not reuse that hash for this build.
· The SDK enums contain INPUT_MAP_POI = 526, which identifies a map point-of-interest input control. It does not reveal the current selected user waypoint or its coordinates.
· The image's .rdata includes the UI asset path platform:/data/ui/loose/map/data/gps. That is a resource path, not evidence of a runtime waypoint global. Nearby strings starting with BLIP_ are UI/Scaleform labels and do not by themselves expose the selected marker.
· The supplied hashes provide the map waypoint getter and current-image handlers for both waypoint lookup and position setting. Their behavior still needs an in-game readback check.

Position-setter candidate found in IDA

· Hash 0x394591B3F36240B7, handler RVA 0x03C0D220, is another position-update candidate. Its 16-byte Entity GUID, 16-byte Vector3, and two booleans feed an internal transform update and it returns a boolean. The public database labels it guess.
· The requested map-waypoint feature instead uses the user-provided setter hash 0x53E25C7ADC65CCAE. Its handler RVA is 0x03C136D0; the stub reads an Entity GUID, Vector3, three boolean slots, and a float slot, then calls sub_145872C60. This helper forwards the supplied Entity and Vector3 into the entity transform/update path.

User-supplied waypoint Native hashes

Hash，Xbox handler RVA，Stub behavior，Call shape used by the C++ feature

0x3954A11BDFD4E440：0x044C0DE0，Calls sub_140D8A740 and writes its byte result to Native return storage，bool()
0x3C0878C4D64CF2F8：0x044BE440，Calls sub_1444F6450 into a 16-byte local and copies it to Native return storage，Vector3()
0x6C660BB25792A0F9：0x03C09D00，Resolves an Entity GUID and reads world coordinates，Vector3(Entity, bool)
0x53E25C7ADC65CCAE：0x03C136D0，Reads Entity GUID, Vector3, three boolean slots and one float slot, then calls sub_145872C60，void(Entity, Vector3, bool, bool, bool, float)

The active-waypoint handler reads state from a singleton at RVA 0x074FC268. Its predicate checks a state byte at +0x2E or a pointer at +0x08. The coordinate getter reads a waypoint object at state +0xB0, calls a virtual position accessor at vtable slot +0x28, then converts/adds a secondary transform. If that waypoint-object pointer is null, the returned 16-byte Vector3 remains zero. The C++ action rejects non-finite coordinates and the zero X/Y pair to avoid sending a missing waypoint to world origin.

sub_145872C60 forwards the supplied Entity and Vector3 into the entity transform/update path. The meanings of the final flags and float have not been recovered from a named SDK signature. The C++ Player button supplies false, false, false, 0.0f, then reads the player coordinates back and logs target, before, and after values. Treat the feature as an in-game test until the readback confirms that the player moved to the marker.

Forum references for menu data

第 12、24 号帖（GTA VI Reversal, Structs and Offsets）描述 protagonist lookups and possible currency categories. Their field meanings and compatibility with the local Scarlett executable still need in-game confirmation.

第 20、27 号帖描述 camera matrices, bones, and a Ped pool. Their compatibility with the local executable is unverified.

November 30 health, repair, and ammo audit

The supplied Native list was cross-checked with the exception-directory handler map and disassembled against the local Scarlett executable with the SHA-256 recorded above.

Hash，Xbox handler RVA，Supplied name，Verified stub layout

0x158C3F087DC97878：0x03C09F50，GET_ENTITY_HEALTH，16-byte Entity argument, signed integer return
0x17CDB10CB8FF5BE9：0x04BCD2C0，GET_PED_MAX_HEALTH，16-byte Ped argument, signed integer return
0x742054EA53D89812：0x03C13BE0，SET_ENTITY_HEALTH，Entity at +0x00, integer at +0x10, source Entity at +0x18, boolean slots at +0x28 and +0x30, void return
0x562E51A9867EED7D：0x04A93300，SET_VEHICLE_FIXED，16-byte vehicle Entity argument, void return
0x543FAA0BF5D54848：0x04A8CA20，_REFILL_AMMO_IN_CURRENT_PED_WEAPON，16-byte Ped argument, boolean return

The current-health worker at RVA 0x05DAB190 converts the internal float to a signed integer. The maximum-health worker at 0x05E8F380 also returns an integer. The restore action uses that maximum with a zero source Entity and false trailing flags, then reads current health back.

The earlier database names for 0x3F1794613C2B48AB and 0x49EC11AA34BD501D are disputed by the supplied list, which labels them _CHANGE_PED_STAMINA and _GET_PED_MAX_STAMINA. The new health feature uses the integer getter and setter hashes in the table above. Gameplay effects require live confirmation.

November 30 remaining controls audit

The added controls use argument layouts observed in the same Scarlett image. SET_VEHICLE_ENGINE_ON takes a 16-byte vehicle and three booleans, SET_VEHICLE_DIRT_LEVEL takes a vehicle and float, and the rotation getter/setter use the same integer rotation order. Uprighting preserves the returned Z rotation and resets X/Y.

SET_CLOCK_TIME reads three integers and a boolean. SET_TIME_SCALE reads a float, and its worker at RVA 0x03E957B0 writes the requested multiplier to RVA 0x06DD88F4. The original request is read before the first override and restored through the Native.

GET_CURR_WEATHER_STATE takes pointers to two uint32 hashes and a float. SET_CURR_WEATHER_STATE takes those two hashes, a float, and a boolean. The hash-to-index lookup at RVA 0x01CD5210 reads the count at 0x0AB45E80 and table pointer at 0x0AB45EB8, with 0x38-byte records whose first member is the hash. Weather selection uses that runtime table. The worker at 0x02370DB0 writes the freeze flag at RVA 0x0AB461D0. The prior transition and freeze flag are retained for restoration.

Stamina getters return float values and the multiplier setters read the float after the 16-byte Ped. Infinite ammo Native 0x494358BE0455E1F9 takes a Ped and boolean. Its worker at 0x04AA0800 resolves the Ped using 0x0526E340, obtains the inventory component with 0x004DD470, and updates bit 0 at component +0x44E. It also updates bit 11 at weapon component +0x15D4, resolved by 0x052DA260. Both original flags are recorded, including the case where they differ.

These observations establish the call layouts and the restoration data locations. Gameplay behavior and cleanup on character transitions still require in-game verification.

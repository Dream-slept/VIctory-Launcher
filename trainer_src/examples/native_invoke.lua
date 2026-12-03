victorymenu.register_tab("Native invoke", function(ui)
    if ui.button("GET_PLAYER_PED then enable invincibility") then
        local queued, request_or_error = victorymenu.native.invoke(
            "0x2DFE46C8D8A0DAA1",
            { args = { "int32" }, returns = "ped" },
            { 0 },
            function(ok, ped_or_error)
                if not ok then
                    victorymenu.log(ped_or_error)
                    return
                end

                local set_queued, set_request_or_error = victorymenu.native.invoke(
                    "0x3BD903475A3C78C9",
                    { args = { "ped", "bool" }, returns = "void" },
                    { ped_or_error, true },
                    function(set_ok, result)
                        if set_ok then
                            victorymenu.log("Invincibility Native completed.")
                        else
                            victorymenu.log(result)
                        end
                    end)
                if not set_queued then victorymenu.log(set_request_or_error) end
            end)
        if not queued then victorymenu.log(request_or_error) end
    end
end)

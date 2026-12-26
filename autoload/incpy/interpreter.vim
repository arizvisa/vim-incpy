""" Public interface for management of the interpreter.

" Start the configured interpreter and attach it to a buffer.
function! incpy#interpreter#start()
    call incpy#internal#execute(g:incpy#PackageName, 'start', [])
    call incpy#internal#setup_view(g:incpy#PackageName)
endfunction

" Stop the running interpreter and detach it from its buffer.
function! incpy#interpreter#stop()
    call incpy#internal#execute(g:incpy#PackageName, 'stop', [])
endfunction

" Restart the configured interpreter by stopping and starting it.
function! incpy#interpreter#restart()
    call incpy#interpreter#stop()
    call incpy#interpreter#start()
endfunction

" Show the currently running interpreter.
function! incpy#interpreter#show()
    let parameters = map(['incpy#WindowPosition', 'incpy#WindowRatio'], 'incpy#python#global_variable(v:val)')
    call incpy#internal#execute_guarded(g:incpy#PackageName, ['show'], parameters, incpy#options#window())
endfunction

" Hide the currently running interpreter.
function! incpy#interpreter#hide()
    call incpy#internal#execute_guarded(g:incpy#PackageName, ['hide'], [])
endfunction

" Quit all of the windows associated with the current interpreter.
function! incpy#interpreter#quit()
    if !exists('g:incpy#BufferId')
        return
    endif

    " Preserve the current tab, window, and current window id.
    let current_tab = tabpagenr()
    let current_window = winnr()
    let current_wid = win_getid(current_window, current_tab)

    " Grab all of the windows that are associated with the terminal buffer.
    let used = win_findbuf(g:incpy#BufferId)

    " Now that we've saved the window and a count of all the available terminal
    " windows, we can go ahead and try to quit all of them.
    call incpy#internal#execute_guarded(g:incpy#PackageName, ['quit'], [])

    " If there are still windows that are available, then the user has cancelled
    " the quit due to there still being unwritten buffers or something. So, we
    " use an autocmd with the current window id to restore the interpreter.
    let available = win_findbuf(g:incpy#BufferId)
    if len(available) < len(used)
        execute printf('autocmd vim-incpy SafeState * ++once call s:restore_interpreters(%d)', current_wid)
    endif
endfunction

function! s:restore_interpreters(window)
    let [tab, window] = win_id2tabwin(a:window)

    " Ensure the tab and window number exist.
    if tab == 0 && window == 0
        return
    elseif !exists('g:incpy#BufferId')
        return
    endif

    " Next we grab all the buffers and check if our buffer still exists.
    let buffers = tabpagebuflist(tab)
    if index(buffers, g:incpy#BufferId) >= 0
        return
    endif

    " If the buffer doesn't exist, then we need to show the interpreter again.
    call win_gotoid(a:window)
    call incpy#interpreter#show()
    call win_gotoid(a:window)
endfunction

" Stop the interpreter's job before the editor checks whether it should exit.
function! incpy#interpreter#exit()
    if !exists('g:incpy#BufferId')
        return
    endif

    " Grab all of the writable buffers and all the terminal-associated buffers.
    let modified = getbufinfo({'bufmodified': 1})
    let writable = filter(modified, 'v:val.bufnr != g:incpy#BufferId && index(["", "acwrite"], getbufvar(v:val.bufnr, "&buftype")) >= 0')
    let available = exists('*term_list')? term_list() : []
    let terminals = filter(available, 'v:val != g:incpy#BufferId && term_getstatus(v:val) =~# "running"')

    " If there is nothing writable or the editor is supposed to write
    " everything, then we are okay to terminate any associated jobs.
    let nowrites = empty(writable) || &autowriteall
    if nowrites && empty(terminals)
        call incpy#internal#execute_guarded(g:incpy#PackageName, ['terminate'], [])
    endif
endfunction

" Release the current interpreter because the editor is really leaving.
function! incpy#interpreter#leave()
    call incpy#internal#execute_guarded(g:incpy#PackageName, ['leave'], [])
endfunction

""" Plugin interface for interacting with the interpreter.

" Execute the lines in the specified range within the current intterpreter.
function! incpy#interpreter#range(begin, end)
    let lines = getline(a:begin, a:end)
    let input_stripped = incpy#string#strip(g:incpy#InputStrip, lines)

    " Verify that the input returned is a type that we support
    if index([v:t_string, v:t_list], type(input_stripped)) < 0
        throw printf("Unable to process the given input due to it being of an unsupported type (%s): %s", typename(input_stripped), input_stripped)
    endif

    " Strip our input prior to its execution, then check its result type
    " to ensure that we can pass to the interpreter without issue.
    let code_stripped = incpy#string#strip(g:incpy#ExecStrip, input_stripped)
    if !(type(code_stripped) == v:t_string || type(code_stripped) == v:t_list)
        throw printf("Unable to execute due to an unknown input type (%s) being returned by %s: %s", typename(code_stripped), 'g:incpy#ExecStrip', code_stripped)
    endif

    " Show the window and then send each line to the interpreter. If any of the
    " lines are empty, then avoid sending that specific line.
    call incpy#internal#execute_guarded(g:incpy#PackageName, ['show'], map(['incpy#WindowPosition', 'incpy#WindowRatio'], 'incpy#python#global_variable(v:val)'), incpy#options#window())
    let l:commands_stripped = (type(code_stripped) == v:t_list)? code_stripped : [code_stripped]
    for command_stripped in l:commands_stripped
        if len(command_stripped) > 0
            call incpy#internal#communicate(g:incpy#PackageName, incpy#string#singleline(g:incpy#ExecFormat, "\"\\"), command_stripped)
        endif
    endfor

    " If the user configured us to follow the output, then do as we were told.
    if g:incpy#OutputFollow
        try | call incpy#ui#window#tail(g:incpy#BufferId) | catch /^Invalid/ | endtry
    endif
endfunction

" Execute the specified line within the current interpreter.
function! incpy#interpreter#execute(line)
    let input_stripped = incpy#string#strip(g:incpy#InputStrip, a:line)
    if index([v:t_string, v:t_list], type(input_stripped)) < 0
        throw printf("Unable to process the given input due to it being of an unsupported type (%s): %s", typename(input_stripped), input_stripped)
    endif

    " Now we need to strip our input for execution.
    let code_stripped = incpy#string#strip(g:incpy#ExecStrip, input_stripped)
    if !(type(code_stripped) == v:t_string || type(code_stripped) == v:t_list)
        throw printf("Unable to execute due to an unknown input type (%s) being returned by %s: %s", typename(code_stripped), 'g:incpy#ExecStrip', code_stripped)
    endif

    " Show the window and send each line from our input to the interpreter. If
    " the stripped code results in an empty string, then skip over the sending.
    call incpy#internal#execute_guarded(g:incpy#PackageName, ['show'], map(['incpy#WindowPosition', 'incpy#WindowRatio'], 'incpy#python#global_variable(v:val)'), incpy#options#window())
    let l:commands_stripped = (type(code_stripped) == v:t_list)? code_stripped : [code_stripped]
    for command_stripped in l:commands_stripped
        if len(command_stripped) > 0
            call incpy#internal#communicate(g:incpy#PackageName, incpy#string#singleline(g:incpy#ExecFormat, "\"\\"), command_stripped)
        endif
    endfor

    " If the user configured us to follow the output, then do as we were told.
    if g:incpy#OutputFollow
        try | call incpy#ui#window#tail(g:incpy#BufferId) | catch /^Invalid/ | endtry
    endif
endfunction

" Execute a line of code within the current interpreter without any encoding,
" stripping, or formatting.
function! incpy#interpreter#execute_raw(line)
    call incpy#internal#execute_guarded(g:incpy#PackageName, ['show'], map(['incpy#WindowPosition', 'incpy#WindowRatio'], 'incpy#python#global_variable(v:val)'), incpy#options#window())
    call incpy#internal#communicate(g:incpy#PackageName, "{}", a:line)
    if g:incpy#OutputFollow
        try | call incpy#ui#window#tail(g:incpy#BufferId) | catch /^Invalid/ | endtry
    endif
endfunction

" Evaluate the expression a:expr within the current interpreter.
function! incpy#interpreter#evaluate(expr)
    let stripped = incpy#string#strip(g:incpy#EvalStrip, a:expr)

    " Evaluate an expression in the target using the plugin. If the stripped
    " expression is an empty string (or list), then there's nothing to do.
    call incpy#internal#execute_guarded(g:incpy#PackageName, ['show'], map(['incpy#WindowPosition', 'incpy#WindowRatio'], 'incpy#python#global_variable(v:val)'), incpy#options#window())
    if len(stripped) > 0
        call incpy#internal#communicate(g:incpy#PackageName, incpy#string#singleline(g:incpy#EvalFormat, "\"\\"), stripped)
    endif

    if g:incpy#OutputFollow
        try | call incpy#ui#window#tail(g:incpy#BufferId) | catch /^Invalid/ | endtry
    endif
endfunction

" Use the current interpreter to print out the help for the given expression.
function! incpy#interpreter#halp(expr)
    let LetMeSeeYouStripped = substitute(a:expr, '^[ \t\n]\+\|[ \t\n]\+$', '', 'g')

    " Execute g:incpy#HelpFormat in the target using the plugin's cached communicator
    if len(LetMeSeeYouStripped) > 0
        call incpy#internal#execute_guarded(g:incpy#PackageName, ['show'], map(['incpy#WindowPosition', 'incpy#WindowRatio'], 'incpy#python#global_variable(v:val)'), incpy#options#window())
        call incpy#internal#communicate(g:incpy#PackageName, incpy#string#singleline(g:incpy#HelpFormat, "\"\\"), incpy#string#escape_double(LetMeSeeYouStripped))
    endif
endfunction

" Execute the contents of the specified file within the current interpreter.
function! incpy#interpreter#execute_file(filename)
    let open_and_execute = printf("with open(%s) as infile: exec(infile.read())", incpy#string#quote_double(a:filename))
    call incpy#internal#execute(g:incpy#PackageName, 'communicate', [incpy#string#quote_single(open_and_execute), 'silent=True'])
endfunction

""" Wrappers that depend on the functions above.
function! incpy#interpreter#execute_range() range
    return incpy#interpreter#range(a:firstline, a:lastline)
endfunction

function! incpy#interpreter#execute_block() range
    let l:block = incpy#ui#selection#block()
    throw printf('Block range execution is currently not implemented')
endfunction

function! incpy#interpreter#execute_selected() range
    let l:block = incpy#ui#selection#current()
    throw printf('Selection range execution is currently not implemented')
endfunction

function! incpy#interpreter#evaluate_range() range
    return incpy#interpreter#evaluate(join(incpy#ui#selection#range()))
endfunction

function! incpy#interpreter#evaluate_block() range
    return incpy#interpreter#evaluate(join(incpy#ui#selection#block()))
endfunction

function! incpy#interpreter#evaluate_selected() range
    return incpy#interpreter#evaluate(join(incpy#ui#selection#current()))
endfunction

function! incpy#interpreter#halp_selected() range
    return incpy#interpreter#halp(join(incpy#ui#selection#current()))
endfunction

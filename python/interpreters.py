import sys, logging, abc, itertools
from . import integer_types, string_types, interface, process, logger

vim, logger = interface.vim, logger.getChild(__name__)

# save initial state
state = tuple(getattr(sys, _) for _ in ['stdin', 'stdout', 'stderr'])

def get_interpreter_frame(*args):
    [frame] = args if args else [sys._getframe()]
    while frame.f_back:
        frame = frame.f_back
    return frame

# interpreter classes
class interpreter(object if sys.version_info.major < 3 else abc.ABC):
    __metaclass__ = abc.ABCMeta

    # methods needed to be implemented by the implementor
    @abc.abstractmethod
    def communicate(self, command, silent=False):
        '''Send the specified command to the currently running interpreter.'''
        raise NotImplementedError

    @abc.abstractmethod
    def start(self, number_or_name):
        '''Start the interpreter within the specified buffer.'''
        raise NotImplementedError

    @abc.abstractmethod
    def stop(self):
        '''Stop the currently running interpreter.'''
        raise NotImplementedError

    @abc.abstractproperty
    def running(self):
        '''Return whether the current interpreter is already running.'''
        raise NotImplementedError

    def terminate(self):
        '''Terminate the interpreter due to the editor being exited as the exit can still be cancelled.'''
        return True

    def leave(self):
        '''Release the interpreter properly since the editor is really leaving.'''
        return True

    # make this thing look kind of like a file
    write = abc.abstractproperty(property())
    writable = abc.abstractproperty(property())
    read = abc.abstractproperty(property())
    readable = abc.abstractproperty(property())
    seek = abc.abstractproperty(property())
    seekable = abc.abstractproperty(property())
    truncate = abc.abstractproperty(property())

class interpreter_with_view(interpreter):
    """
    This base class is responsible for managing the view for an
    interpreter. The view contains the buffer that is modified
    and is responsible for managing the windows that target it.
    """

    def __init__(self):
        self.__view__ = None

    def __repr__(self):
        cls, buffer = self.__class__, self.view.buffer if self.view else None

        buffer_description = "{:d}".format(buffer.number) if buffer else 'missing'
        if self.view and self.view.windows:
            count = vim.window.count()
            return "<{:s} buffer:{:s} ({:s})>".format('.'.join([getattr(cls, '__module__', __name__), cls.__name__]), buffer_description, "{:d}".format(count) if len(self.view.windows) == count else "{:d}/{:d}".format(len(self.view.windows), count))

        count = len(vim.buffer.windows(buffer.number)) if buffer else 0
        return "<{:s} buffer:{:s} {:s}>".format('.'.join([getattr(cls, '__module__', __name__), cls.__name__]), buffer_description, "({:d})".format(count) if count else 'hidden')

    # properties needed by each interpreter.
    @property
    def view(self):
        if self.__view__:
            return self.__view__
        cls = self.__class__
        components = [getattr(cls, name, __name__) for name in ['__module__', '__name__'] if hasattr(cls, name)]
        raise vim.error("Unable to access the view for the selected interpreter{:s}.".format(" ({:s})".format('.'.join(filter(None, components))) if components else ''))

    @property
    def buffer(self):
        return self.view.buffer.number

    # forward everything that makes this look like a file to the view
    write = property(fget=lambda self: self.view.write)
    writable = property(fget=lambda self: self.view.writable)
    read = property(fget=lambda self: self.view.read)
    readable = property(fget=lambda self: self.view.readable)
    seek = property(fget=lambda self: self.view.seek)
    seekable = property(fget=lambda self: self.view.seekable)
    truncate = property(fget=lambda self: self.view.truncate)

    __scratch_options = {
        'buftype': "'{:s}'".format('nofile'),
        'bufhidden': "'{:s}'".format('hide'),
        'swapfile': "{:d}".format(0),
        'buflisted': "{:d}".format(0),
    }

    @abc.abstractmethod
    def start(self, number_or_name_or_view):
        '''Save or create a view for the specified buffer and return it.'''
        if isinstance(number_or_name_or_view, integer_types):
            buffer = number_or_name_or_view
        elif isinstance(number_or_name_or_view, string_types):
            scratch = vim.buffer.new(number_or_name_or_view)
            for option, value in self.__scratch_options.items():
                vim.command("call setbufvar({:d}, '&{:s}', {:s})".format(scratch, option, value))
            buffer = scratch

        # if we were given a view as the parameter, then just use it.
        elif isinstance(number_or_name_or_view, interface.multiview):
            self.__view__ = view = number_or_name_or_view
            return view.buffer.number
        else:
            cls = self.__class__
            raise vim.error("Unsupported type ({!s}) cannot be assigned to the view for {:s}.".format(number_or_name_or_view.__class__, '.'.join([getattr(cls, '__module__', __name__), cls.__name__])))

        # first create a multiview for the buffer and then check to see if the
        # view for the current interpreter is alive and has a buffer attached to
        # it. if it does, then we update the other view so that all of its
        # windows now point at our new buffer rather than the former one.
        other, view = self.__view__, interface.multiview(buffer)
        if other and other.buffer.exists and other.buffer.number != buffer:
            view.update(other)
        self.__view__ = view
        return view

    # window management using the view
    def show(self, position, ratio_or_size, *options, **kwoptions):
        '''Show a window to the interpreter at the specified position with the given ratio or size.'''
        if position not in {'left', 'right', 'above', 'below'}:
            raise vim.error("Unsupported window position ({:s}) was specified.".format(position))

        elif not isinstance(ratio_or_size, (float, integer_types)):
            raise vim.error("Unexpected type ({!s}) was specified as the ratio or size.".format(ratio_or_size.__class__))

        # figure out the correct window size. if we were given a floating-point
        # number, then this is a percentage of the current dimensions. otherwise,
        # it's just a number of columns or rows depending on the chosen position.
        ratio, (width, height) = ratio_or_size, vim.dimensions
        size = ratio if isinstance(ratio_or_size, integer_types) else ratio * height if position in {'above', 'below'} else ratio * width

        # now we need to extract the window options. we support both
        # positional parameters and keyword parameters to build them.
        [woptions] = options if options else [{}]
        woptions.update(kwoptions)

        # last thing to do is to show a window to the buffer using the
        # view. we need to know the tab, though, so we extract that too.
        tab = woptions.pop('tab', 0)
        return self.view.show(tab, position, size, **woptions)

    def hide(self, tab=0):
        '''Hide the interpreter window that is visible on the specified tab.'''
        windows = {window for window in self.available(tab)}

        # now we need to figure out which window to hide in the tab. there can
        # be more than one open, due to the user being able to manage things
        # outside the plugin. but, we only focus on the windows that we manage.
        ours = self.view.windows & windows

        # we hide the largest one first which means we'll need to
        # sort our list of managed windows by their dimensions.
        Fkey_window_area = lambda window: (lambda width, height: width * height)(*vim.window.dimensions(window))
        ordered = sorted(ours, key=Fkey_window_area)

        # grab the largest window from our sorted list, and proceed to hide it.
        window = next(reversed(ordered), 0)
        if window and vim.window.exists(window):
            return True if self.view.hide(window) > -1 else False
        return False

    def available(self, tab=0):
        '''Return a list of the windows for the current interpreter on the specified tab.'''
        available = vim.tab.windows(tab if tab else vim.tab.current())
        windows = vim.buffer.windows(self.buffer)
        return [window for window in available & windows]

    def quit(self):
        '''Hide the interpreter windows in the current tab if they are the only relevant windows left.'''
        tab, current = vim.tab.current(), vim.window.current()

        # start filtering out preview and help windows like vim already does it.
        others, available = set(), self.available(tab)
        for window in vim.tab.windows(tab):
            winbuffer = int(vim.eval("winbufnr({:d})".format(window)))
            wintype = vim.window.type(window)
            buftype = vim.buffer.local(winbuffer, 'buftype')
            if window == current:
                continue
            elif wintype == 'preview':
                continue
            elif buftype == 'help':
                continue
            else:
                others.add(window)
            continue

        # go through the available windows and figure out what we need to hide.
        ours = others & set(available)
        if not ours or others - ours:
            hidden = []
        else:
            hidden = [self.view.hide(window) for window in ours]
        return True if hidden else False

class internal(interpreter_with_view):
    """
    This class represents an interpreter that uses the internal
    python instance that is started by the editor. It can be
    used to execute python in an arbitrary scope that is specifed
    during instantiation of the class. The parameters for the
    class are the same as the parameters for the "exec" keyword.
    """

    def __init__(self, *context):
        super(internal, self).__init__()
        self.logger = logger.getChild('internal')
        self.state = ()

        # validate that we were given a valid number of scopes
        # for executing the python interpreter within.
        if len(context) not in {0, 1, 2, min(sys.version_info.major, 3)}:
            cls = self.__class__
            raise vim.error("Unexpected number of scopes ({:d}) were used to instantiate the {:s} class.".format(len(context), '.'.join([getattr(cls, '__module__', __name__), cls.__name__])))

        # if we were given a scope for executing python, then fill
        # them out so we have enough parameters for calling `exec`.
        elif context:
            default = [scope for scope in itertools.chain([globals(), locals()], [] if sys.version_info.major < 3 else [None])]
            clamped = [scope for scope in itertools.chain(context, default[-len(default) + len(context):])]
            workspace = clamped[:len(default)]

        # if we weren't given any scopes, then we need to figure
        # out ourselves whichever one we'll be interacting with.
        else:
            frame = get_interpreter_frame()
            workspace = [getattr(frame, attribute) for attribute in ['f_globals', 'f_locals']]

        # now we'll assign the scopes that were specified to a
        # private property that we can access if necessary.
        self.__workspace__ = [scope for scope in workspace]

    @property
    def running(self):
        '''Return whether the internal interpreter is currently attached to its buffer.'''
        return True if self.state else False

    def start(self, name=''):
        '''Start the internal interpreter by attaching it to a new buffer with the specified name.'''
        if self.running:
            return True

        # now we can go and create the view starting it with the window name.
        view = super(internal, self).start(name or vim.gvars['incpy#WindowName'])

        # after creating the view, back up the current stdin, stdout, and stderr.
        self.state = sys.stdin, sys.stdout, sys.stderr

        # notify the user
        self.logger.debug("Redirecting sys.stdin, sys.stdout, and sys.stderr to {!r}.".format(view))

        # add a handler for python output window so that it catches everything
        handler = logging.StreamHandler(view)
        handler.setFormatter(logging.Formatter(logging.BASIC_FORMAT, None))
        self.logger.addHandler(handler)

        # finally we can redirect all the output as was promised.
        _, sys.stdout, sys.stderr = None, view, view
        return True

    def stop(self):
        '''Stop the internal interpreter by detaching it from its associated buffer.'''
        cls = self.__class__

        # if the internal interpreter isn't running, then there's nothing to do.
        if not self.running:
            return True

        # if there is no state, then the interpreter was never attached.
        elif not self.state:
            self.logger.fatal("Refusing to stop {:s} as it has not yet been started.".format('.'.join([getattr(cls, '__module__', __name__), cls.__name__])))
            return False

        # remove the python output window formatter from the interpreter's logger.
        self.logger.debug("Removing window handler from logger for {:s}.".format('.'.join([getattr(cls, '__module__', __name__), cls.__name__])))

        try:
            iterable = (L for L in self.logger.handlers if isinstance(L, logging.StreamHandler) and L.stream == self.view)
            self.logger.removeHandler(next(iterable))

        except StopIteration:
            pass

        # notify the user that we're restoring the original state
        self.logger.debug("Restoring sys.stdin, sys.stdout, and sys.stderr from {:s}.".format('.'.join([getattr(cls, '__module__', __name__), cls.__name__])))
        (sys.stdin, sys.stdout, sys.stderr), self.state = self.state, ()
        return True

    def leave(self):
        '''Return the original state because the editor is exiting.'''
        return self.stop() if self.state else True

    def communicate(self, data, silent=False):
        '''Send the specified data as input to the internal interpreter.'''
        echonewline = vim.gvars['incpy#EchoNewline']
        if vim.gvars['incpy#Echo'] and not silent:
            echoformat = vim.gvars['incpy#EchoFormat']
            lines = data.split('\n')
            iterable = (index for index, item in enumerate(lines[::-1]) if item.strip())
            trimmed = next(iterable, 0)
            echo = '\n'.join(map(echoformat.format, lines[:-trimmed] if trimmed > 0 else lines))
            self.write(echonewline.format(echo))

        # extract the scopes that we were instantiated with
        # and execute the code we were given within them.
        globals, locals, closure = (self.__workspace__ + 3 * [None])[:3]
        exec("exec(data, globals, locals{:s})".format(', closure=closure' if sys.version_info.major >= 3 and sys.version_info.minor >= 11 else ''))

class external(interpreter_with_view):
    """
    This interpreter is responsible for spawning an arbitrary
    process and capturing its output directly into a buffer.
    When instantiating this class, its parameters contain the
    command to execute along with any options for its execution.
    """

    def __init__(self, command, **kwargs):
        super(external, self).__init__()
        self.logger = logger.getChild('external')
        self.instance = None

        self.command = command
        self.command_options = kwargs.get('options', {})

    def __repr__(self):
        res = super(external, self).__repr__()
        if self.instance and self.instance.running:
            return "{:s} {{{!r} {:s}}}".format(res, self.instance, self.command)
        return "{:s} {{{!s}}}".format(res, self.instance)

    @property
    def running(self):
        '''Return whether the external interpreter process is currently running.'''
        if self.instance and self.instance.running:
            return True
        return False

    def start(self, name=''):
        '''Start the process associated with the external interpreter in a buffer with the specified name.'''
        cls = self.__class__
        if self.running:
            return True

        # now we can create the view using the configured window name.
        view = super(external, self).start(name or vim.gvars['incpy#WindowName'])

        self.logger.debug("Spawning process for {:s} in buffer {:d} with command: {:s}.".format('.'.join([getattr(cls, '__module__', __name__), cls.__name__]), self.buffer, self.command))
        self.instance = instance = process.spawn(view.write, self.command, **self.command_options)
        self.logger.info("Process {:d} ({:#x}) has been started for {:s}.".format(self.instance.id, self.instance.id, '.'.join([getattr(cls, '__module__', __name__), cls.__name__])))

        # FIXME: worth verifying that the process was started successfully.
        return True

    def stop(self):
        '''Stop the process associated with the external interpreter.'''
        cls = self.__class__

        # if the interpreter is already not running, there's nothing to do.
        if not self.running:
            return True

        # if there is no instance, then the interpreter was never started.
        elif not self.instance:
            self.logger.fatal("Refusing to stop process for {:s} which has never been started.".format('.'.join([getattr(cls, '__module__', __name__), cls.__name__])))
            return False

        # if the process instance is not running, then there's nothing to do.
        elif not self.instance.running:
            self.logger.fatal("Refusing to stop process for {:s} which has already been terminated.".format('.'.join([getattr(cls, '__module__', __name__), cls.__name__]), self.instance))
            return False

        self.logger.info("Killing process {:d} ({:#x}) started by {:s}.".format(self.instance.id, self.instance.id, '.'.join([getattr(cls, '__module__', __name__), cls.__name__])))
        self.instance.stop()
        return True

    def leave(self):
        '''Stop the external process instance because the editor is exiting.'''
        if self.instance and self.instance.running:
            return self.stop()
        return True

    def communicate(self, data, silent=False):
        '''Send the specified data as input to the external process.'''
        echonewline = vim.gvars['incpy#EchoNewline']
        if vim.gvars['incpy#Echo'] and not silent:
            echoformat = vim.gvars['incpy#EchoFormat']
            lines = data.split('\n')
            iterable = (index for index, item in enumerate(lines[::-1]) if item.strip())
            trimmed = next(iterable, 0)
            echo = '\n'.join(map(echoformat.format, lines[:-trimmed] if trimmed > 0 else lines))
            self.write(echonewline.format(echo))
        self.instance.write(data)

class terminal(interpreter_with_view):
    """
    This interpreter is responsible for spawning an arbitrary
    process as a terminal job which writes its output directly
    into a buffer. This requires the editor to be compiled with
    the "terminal" feature enabled. When instantiating this
    class, the parameters include the command to execute along
    with any options responsible for starting the terminal job.
    """

    def __init__(self, command, **kwargs):
        super(terminal, self).__init__()

        self.logger = logger.getChild('terminal')
        self.command = command

        # set some reasonable terminal options for the command.
        default_options = {
            "hidden": 1,
            "stoponexit": 'term',
            "term_kill": 'hup',
            "term_finish": "open",
        }

        # update the options with the buffer name and any
        # options that were provided to us by the caller.
        options = {key : value for key, value in default_options.items()}
        options.update(kwargs)
        self.command_options = options

    def __repr__(self):
        res = super(terminal, self).__repr__()
        return "{:s} {{{!r}}}".format(res, self.command)

    def communicate(self, data, silent=False):
        '''Send the specified data as input to the terminal process.'''
        echonewline = vim.gvars['incpy#EchoNewline']
        if vim.gvars['incpy#Echo'] and not silent:
            echoformat = vim.gvars['incpy#EchoFormat']
            lines = data.split('\n')
            iterable = (index for index, item in enumerate(lines[::-1]) if item.strip())
            trimmed = next(iterable, 0)

            # Terminals don't let you modify or edit the buffer in any way
            #echo = '\n'.join(map(echoformat.format, lines[:-trimmed] if trimmed > 0 else lines))
            #self.write(echonewline.format(echo))

        vim.terminal.send(self.buffer, data)

    @property
    def running(self):
        '''Return whether the terminal job for the current interpreter is running.'''
        view = self.__view__
        if not view:
            return False
        elif not view.buffer.exists:
            return False

        # Now we need to check the buffer to see if it's up and running.
        buffer = view.buffer.number
        if vim.terminal.exists(buffer):
            return 'running' in vim.terminal.status(buffer)
        return False

    def start(self, name=''):
        '''Start the process associated with the terminal interpreter in a new buffer with the specified name.'''
        if self.running:
            return True

        # grab the default options for running the command.
        options = {key : value for key, value in self.command_options.items()}

        # because python is maintained by fucking idiots
        ignored_env = {'PAGER', 'MANPAGER'}
        filtered_env = {name : '' if name in ignored_env else value for name, value in __import__('os').environ.items() if name not in ignored_env}
        filtered_env['TERM'] = 'emacs'
        #options['env'] = vim.Dictionary(filtered_env)   # because VIM doesn't do what it's told recursively

        # create the new terminal to get the buffer for the process.
        options['term_name'] = name or vim.gvars['incpy#WindowName']
        buffer = vim.terminal.start(self.command, **options)
        return super(terminal, self).start(buffer)

    def terminate(self):
        '''Kill the terminal job so that it does not block the editor from leaving.'''
        cls, buffer = self.__class__, self.buffer
        if not vim.terminal.exists(buffer):
            return True
        elif 'running' not in vim.terminal.status(buffer):
            return True

        # close the buffer which should kill the terminal process. if the buffer
        # still exists after we close it, then log a warning before failing.
        vim.buffer.close(buffer)
        if vim.terminal.exists(buffer):
            self.logger.fatal("Unable to terminate the process for {:s} associated with buffer {:d} before exiting.".format('.'.join([getattr(cls, '__module__', __name__), cls.__name__]), buffer))
            return False
        return True

    def stop(self):
        '''Stop the process associated with the terminal interpreter.'''
        cls = self.__class__

        # if the terminal process is not running, then we can return success.
        if not self.running:
            return True

        # now that we know the buffer is valid, we need to verify that the job
        # actually exists and is associated with the buffer.
        buffer = self.buffer
        if not vim.terminal.exists(buffer):
            self.logger.fatal("Unable to stop terminal process for {:s} due to its job not being found in buffer {:d}.".format('.'.join([getattr(cls, '__module__', __name__), cls.__name__]), buffer))
            return False

        # now we can get the process id for the purpose of logging.
        else:
            info = vim.terminal.info(buffer)
            pid = info['process']

        # attempt to stop the job object using the buffer.
        self.logger.info("Stopping job {:d} ({:#x}) started by {:s}.".format(pid, pid, '.'.join([getattr(cls, '__module__', __name__), cls.__name__])))
        ok = vim.terminal.stop(buffer)
        if not ok:
            raise vim.error("Unexpected error trying to stop job for {:s} using `{:s}`.".format('.'.join([getattr(cls, '__module__', __name__), cls.__name__]), 'job_stop'))

        # verify that the job was actually stopped.
        status = vim.terminal.wait(buffer) or vim.terminal.status(buffer)
        if status != 'finished':
            self.logger.fatal("Unable to stop job in buffer {:d} for {:s} ({:s}).".format(self.buffer, '.'.join([getattr(cls, '__module__', __name__), cls.__name__]), status))
            return False

        self.logger.info("Successfully terminated job {:d} ({:#x}) in buffer {:d} for {:s}.".format(pid, pid, self.buffer, '.'.join([getattr(cls, '__module__', __name__), cls.__name__])))
        return True

class neoterminal(terminal):
    """
    This interpreter is responsible for spawning an arbitrary
    process as a terminal job in the neovim editor. Specifically,
    the "termopen()" function replaces the _current_ buffer with
    the terminal. That buffer must also be unmodified for things
    to work. So, we inherit from the original `terminal` class and
    ensure that we create an empty buffer before starting things.
    """

    def start(self, name=''):
        '''Start the process associated with the terminal interpreter in a new buffer with the specified name.'''
        old = vim.window.current()

        # if the terminal job is started, then we don't need to start anything.
        if self.running:
            return True

        # in neovim, the documentation for "termopen" notes that it will connect the
        # new pty-session to the _current_ buffer. the buffer is also required to be
        # unmodified. so, to accommodate neovim, we create an empty buffer immediately.
        bname = name or vim.gvars['incpy#WindowName']
        number = vim.eval("bufadd('{:s}')".format(bname.replace("'", "''")))

        # now we need open a window for the buffer and put it in focus in order
        # for it to be considered the "current buffer". we use a preview window
        # because it is easy to close since we don't need to know the window id.
        # this is an alternative to the workaround for issue neovim/neovim#30765.
        if vim.gvars['incpy#WindowPreview']:
            vim.command("noautocmd silent pedit! #{:d} | wincmd P".format(number))
        else:
            vim.command("noautocmd silent split! #{:d}".format(number))
        window = vim.window.current()
        preview = vim.window.type(window) == 'preview'

        # the new window should be in focus with the scratch buffer. we should
        # be okay to start the terminal process without replacing a buffer that
        # the user is currently editing.
        options = {key : value for key, value in self.command_options.items()}
        buffer = vim.terminal.start(self.command, **options)

        # now we have the buffer number for the job and can hand it to our super.
        view = super(terminal, self).start(buffer)

        # finally we select the window that was originally in focus, and then
        # close the window so the caller can be responsible for view management.
        vim.window.select(window)
        vim.command("noautocmd silent {:s}close!".format('p' if preview else ''))
        vim.window.select(old)
        return True

    def show(self, position, ratio_or_size, *options, **kwoptions):
        '''Show a window to the neovim interpreter at the specified position with the given ratio or size.'''
        kwoptions.pop('buftype', None)

        # XXX: neovim doesn't let you set the "buftype" option on a "terminal"
        #      window. so, we need to filter it from the options we were given.
        iterable = ((arg, arg.pop('buftype', None)) for arg in options)
        filtered = [arg for arg, _ in iterable]
        return super(neoterminal, self).show(position, ratio_or_size, *filtered, **kwoptions)

    def terminate(self):
        '''Kill the terminal job so that it does not block the editor from leaving.'''
        return True

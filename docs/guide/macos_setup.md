# macOS setup

Bootstrapping an Airbreak Plus build environment on macOS. Note that this guide was tested on macOS 27.2.1.

After this guide you'll have the toolchain ready and the repo cloned.

From there, continue with the quickstart for the target platform:

- [Air10 Quickstart](quickstart.md)
- [Air11 Quickstart](as11/quickstart.md)

## Contents

- [Install Homebrew and toolchain](#install-homebrew-and-toolchain)
- [Clone the repository](#clone-the-repository)
- [Next](#next)

## Install Homebrew and Toolchain

Open Terminal.app. If you don't already have the Homebrew package manager installed, follow the instructions on [the Homebrew website](https://brew.sh). 

As of this writing, the command is:
```zsh
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```
If you don't already have them installed, Homebrew will automatically install the Xcode command line tools from Apple. These tools are necessary to build software that Homebrew provides.

Once Homebrew is installed, you can install the dependencies that Airbreak Plus requires, including a newer version of make, openocd, the gcc toolchain, and optionally a newer python with python-tk for Airbreaker.

```zsh
brew install make arm-none-eabi-gcc open-ocd
brew install python3 python-tk # Optional; required only for [Airbreaker](airbreaker.md)
echo 'PATH="/opt/homebrew/opt/make/libexec/gnubin:$PATH"' >> ~/.zshrc 
source ~/.zshrc
```

If you plan to use the serial interface, you will need to install pyserial from pip. Follow these directions to install pyserial in a virtual environment for your project:
```zsh
python3 -m venv venv # create a virtualenv for your airbreak-plus project
source venv/bin/activate # activate the virtualenv
python3 -m pip install pyserial # install pyserial
```

## Clone the repository

```bash
mkdir -p ~/git
cd ~/git
git clone https://github.com/m-kozlowski/airbreak-plus
cd airbreak-plus
```

## Next

- [Air10 Quickstart](quickstart.md)
- [Air11 Quickstart](as11/quickstart.md)
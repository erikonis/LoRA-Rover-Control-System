`code.py` and `code2.py` are from labs and can be deleted basically. I used them to construct hardware layer classes.

What we need now:
We need the Software layer with network that inherits from hardware layer that would provide more complex functionality. 
- In Software layer we process the packets and understand the commands. Also here we differentiate the different roles of the nodes (sender, relay, endpoint).
- Network layer implements our mesh network coordination, management and forwarding.

`recycle/` provides some old code for the network. However, the connection layer was not organized and did not work, therefore I had to nuclear everything and build the hardware layer on my own.

I think there is still a lot of usable functionality in the `recycle/` folder that we need to translate to the Software-Network layer architecture (more precisely in the `recycle/toDevice` folder). The only thing that would change is the Rover's code. Otherwise the whole paradigm used closely reseambles what we need to achieve.
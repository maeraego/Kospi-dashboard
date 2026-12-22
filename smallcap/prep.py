from bt import prep
if __name__=='__main__':
    C,Cf,u=prep(); u.to_pickle('u.pkl'); C.to_pickle('C.pkl'); print(u.shape)

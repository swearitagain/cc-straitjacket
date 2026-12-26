import numpy as np
from scipy.sparse.csgraph import connected_components
from scipy.sparse import coo_matrix


def groups(v, t):
    verts, inv = np.unique(v["p"].round(5), axis=0, return_inverse=True)
    f = inv[t]
    mat = coo_matrix((np.ones(f.size), (f.ravel(), f[:, [1, 2, 0]].ravel())), shape=(len(verts),) * 2)
    n, cb = connected_components(mat, directed=False)
    return cb[inv]
